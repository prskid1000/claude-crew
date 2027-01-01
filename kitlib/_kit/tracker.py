"""Tracker (adapter, prior; ask bugs: _kit/ask_bugs.py, re-exported here; _kit/vendors/tracker_local.py mine-only selection;
vendors: kitlib/_kit/vendors/tracker_<type>.py, each registers itself with adapters.register('tracker', <name>, verbs)).
Task = dict {id, name, status, url, parent, assignees, list, subtasks, description, tags?, descriptionRaw?} (tr_task shape).
Each def names its old function. Steps that live in crafty/lib/task_items.py and lib/process_gates.py (scope roles, inTest
proof, kit table, naming, process gates) are called through hook(): the function of that name in crafty.lib.task_items or
crafty.lib.process_gates once area crafty ports it; until then a neutral default (HOOK_DEFAULTS).
Vendors init() loads: kitlib/_kit/vendors/tracker_local.py (command, none; always), kitlib/_kit/vendors/tracker_clickup.py,
kitlib/_kit/vendors/tracker_jira.py (jira, jira-server), kitlib/_kit/vendors/tracker_azure.py, kitlib/_kit/vendors/tracker_linear.py,
kitlib/_kit/vendors/tracker_youtrack.py (the last four share kitlib/_kit/vendors/tracker_rest.py), github / gitlab: host_<kind>.py
Sections: L35-84 hooks · L87-177 setup · L180-447 helpers · L450-663 reads · L666-1492 writes · L1495-1605 prior ·
  L1608-1617 moved
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import collections, contextlib, difflib, html, importlib, json, os, re, sys, time, uuid
import os.path as osp
from urllib.parse import quote, unquote

from . import adapters
from .clock import minutes_since, parse
from .config import conf, setting, tracker_type, value, vocab
from .jsonio import read_state, read_text, update_task_index, write_atomic
from .locks import locked
from .log import write_log
from .paths import hash_text, kit_path, kit_stamp

TYPE = ''              # $__trType (init sets it)
DRY = False            # $__trDry (-DryRun / KIT_TRACKER_DRYRUN=1)
LAST_DESC_BACKUP = ''  # $script:KitDescBackup: the file set_description backed the old text up to
MRS_HEADING = 'MRs (merge order)'   # the retired MRs comment: never written
_MEMO, _URLS, _ST = {}, {}, {'owner': None, 'me': None, 'statuses': None, 'init': False}
MARK_LINK_RX = r'\[\u200B(?:\]\(|\|)https?://kit\.invalid/m/([^)\]\s]+)[)\]]'
VENDOR_OF = {'jira-server': 'tracker_jira', 'command': 'tracker_local', 'none': 'tracker_local', 'github': 'host_github',
             'gitlab': 'host_gitlab', 'gitea': 'host_gitea', 'bitbucket': 'host_bitbucket', 'azure': 'tracker_azure'}


# ---- hooks: task-items / process-gates steps (area crafty)
def _word(s):
    return re.sub(r'[\W_]', '', str(s or '')).lower()


HOOK_DEFAULTS: dict = {   # bare dict: each hook returns what its crafty function returns
    'role_names': lambda role, scope='': [n for n in statuses().get(role, []) if n],
    'tracker_status_key': lambda name, scope='': next((k for k, v in statuses().items() if any(_word(x) == _word(name) for x in v)), '') if str(name or '').strip() else '',
    'resolve_tracker_id': lambda i, soft=False: i, 'save_tracker_key': lambda t: None, 'scope_status': lambda scope, status: '',
    'status_write': lambda i, status, back, was: '', 'in_test_write': lambda i, raw, status, proof, scope, say=True: status,
    'complete_status_write': lambda i, status, r, was, back: None, 'send_queued_status': lambda i, status, back='': _set_status_raw(i, status),
    'process_gate': lambda gate, payload=None: {'ok': True, 'why': ''}, 'assert_code': lambda kind, text, ref='': None,
    'get_step': lambda key: setting(key), 'task_text_gaps': lambda name, desc, subtask=False: [],
    'resolve_task_name': lambda name, parent='', area='', no_allocate=False: name, 'name_meta': lambda: None,
    'shape_meta': lambda d, key: {}, 'task_meta': lambda desc: {}, 'set_task_meta': lambda desc, meta: desc,
    'new_task_tags': lambda i, parent='': None, 'sync_tracker_parent': lambda i='', status='', parent_id='', new_child=False: None,
    'update_parent_meta': lambda parent: None, 'new_name': lambda kind, topic='', d='', cap=12: _new_name_default(kind, topic, d),
    'doc_label_rx': lambda: '', 'rename_name': lambda i, name: name,
    'bug_name': lambda name: name, 'bug_task': lambda t: '[bug]' in str((t or {}).get('name') or '').lower(),
    'same_area': lambda t, ask: True, 'group_parent': lambda name: False,
}


class _Unported:
    """A hook with no crafty function and no default: falsy (callers test `if not f`), calling it raises NotImplementedError."""
    def __init__(self, name):
        self.name = name

    def __bool__(self):
        return False

    def __call__(self, *a, **k):
        raise NotImplementedError(f'tracker hook {self.name} (crafty task-items / process-gates) is not ported yet')


def hook(name):
    """The crafty port's function of that name (crafty.lib.task_items, crafty.lib.process_gates), else HOOK_DEFAULTS[name], else
    a falsy _Unported whose call raises NotImplementedError (never None: a direct call fails with the hook's name)."""
    for m in ('crafty.lib.task_items', 'crafty.lib.process_gates'):
        try:
            f = getattr(importlib.import_module(m), name, None)
        except ImportError:
            continue
        if callable(f):
            return f
    return HOOK_DEFAULTS.get(name) or _Unported(name)


def _warn(m):
    print(f'WARNING: {m}', file=sys.stderr)


# ---- setup: type, statuses, vendors
def init(type_='', dry_run=False):
    """tracker type (arg, KIT_TRACKER_TYPE, tracker.type) and dry run; loads tracker_local + its vendor."""
    global TYPE, DRY
    TYPE = str(type_ or tracker_type()).lower()
    DRY = bool(dry_run or os.environ.get('KIT_TRACKER_DRYRUN') == '1')
    _ST['init'] = True
    for m in dict.fromkeys(['tracker_local', VENDOR_OF.get(TYPE, f'tracker_{re.sub(r"[^a-z0-9]", "_", TYPE)}')]):
        try:
            importlib.import_module(f'_kit.vendors.{m}')
        except ModuleNotFoundError:
            pass
    return TYPE


def _ensure():
    if not _ST['init']:
        init()
    return TYPE


def statuses():
    """$__trStatus: role -> names (vocab.json statuses, then tracker.statuses); null / [] = the role is off."""
    if _ST['statuses'] is None:
        st = {}
        for src in (vocab().get('statuses'), setting('tracker.statuses', None)):
            for k, v in (src or {}).items() if isinstance(src, dict) else ():
                st[k] = [str(x) for x in (v if isinstance(v, list) else [v]) if x is not None and str(x).strip()]
        _ST['statuses'] = st
    return _ST['statuses']


def label_prefix():
    """$__trLp: github / gitlab status labels (tracker.statusLabelPrefix)."""
    return str(setting('tracker.statusLabelPrefix', 'status:'))


def tracker_repo():
    """$__trRepo: tracker.repo."""
    return str(setting('tracker.repo', ''))


def status_key(name):
    """ConvertTo-TrackerStatusKey: in-test, in test -> inTest; a role's default name (inReview, 'for review') -> review; else as given."""
    n = _word(name)
    st = statuses()
    return next((k for k in st if k.lower() == n), None) or next((k for k, v in st.items() if n and any(_word(x) == n for x in v)), name)


def resolve_status(key, scope=''):
    """Resolve-TrackerStatus: a role -> its first name in the scope ('' = the status is off); not a role: as given."""
    k = status_key(key)
    if k in statuses():
        return str((list(hook('role_names')(k, scope)) or [''])[0])
    return key


def status_off(key):
    """Test-TrackerStatusOff: null role or steps.tracker.<role> off."""
    k = status_key(key)
    from . import steps
    return (k in statuses() and not statuses()[k]) or steps.step(f'steps.tracker.{k}') == 'off'   # a null name: the board has no such column


def status_is(status, logical, scope=''):
    """Test-TrackerStatus: a live status name is one of the kit roles."""
    k = hook('tracker_status_key')(status, scope)
    ls = [logical] if isinstance(logical, str) else list(logical or [])
    return bool(k and any(str(x).lower() == str(k).lower() for x in ls))


def task_tag_rx():
    """Compile task-tag extraction regex for branches/MRs (tracker.branchRx, branchTag, or vocab pattern)."""
    rx = str(setting('tracker.branchRx', ''))
    if rx:
        return rx
    c = conf()
    if c.tracker_tag:
        return f'(?i){re.escape(c.tracker_tag)}(?P<id>[A-Za-z0-9]+)'
    v = (vocab().get('trackers') or {}).get(c.tracker_type) or {}
    if v.get('branchRx'):
        return str(v['branchRx'])
    return f'(?<![A-Za-z0-9])(?P<id>{v["idPattern"]})(?![A-Za-z0-9])' if v.get('idPattern') else ''


def is_task_id(tid):
    """False when tid cannot be this tracker's task id (vocab.json trackers.<type>.idShape / idPattern; neither: any id): an item with no task gets no lookup, link or tag."""
    c = conf()
    v = (vocab().get('trackers') or {}).get(c.tracker_type) or {}
    rx, tag, t = v.get('idShape') or v.get('idPattern'), c.tracker_tag or '', str(tid or '')
    return bool(t) and (not rx or bool(re.fullmatch(rx, t[len(tag):] if tag and t.lower().startswith(tag.lower()) else t)))


# ---- helpers: shared by the vendors (old __Tr*)
def path_like(s):
    """Return True if string looks like a local filesystem path or text/JSON file path."""
    t = str(s or '').strip()
    return bool(t and not re.search(r'[\r\n]', t) and not re.match(r'^\w+://', t) and (
        re.match(r'^(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|~[\\/]|\\\\)', t) or (not re.search(r'\s', t) and re.search(r'(?i)\.(md|txt|json)$', t))))


def tr_text(s):
    """__TrText: a file's text, else the text; a path-like non-file raises."""
    s = '' if s is None else str(s)
    if s and len(s) < 260 and not re.search(r'[\r\n<>|"*?]', s) and osp.isfile(s):
        return read_text(s) or ''
    if path_like(s):
        raise ValueError(f"tracker: no such file '{s.strip()}': nothing written (a body that looks like a path must be an existing file; pass the text itself or -File <existing file>)")
    return s


def tr_quote(a):
    return ' '.join('"' + str(x).replace('"', '\\"') + '"' if re.search(r'[\s"]', str(x)) or str(x) == '' else str(x) for x in a)


def tr_short(s):
    s = str(s or '')
    if re.search(r'(?i)<(!doctype\s+html|html)\b', s):   # an HTML error page (a proxy's 400): its visible text, not the markup cut at <!DOCTYPE
        s = re.sub(r'\s+', ' ', html.unescape(re.sub(r'(?is)<(script|style)\b.*?</\1\s*>|<[^>]+>', ' ', s))).strip()
    s = re.sub(r'\r?\n', r'\\n', s)
    return s[:157] + '...' if len(s) > 160 else s


def tr_cli(exe, args):
    """__TrCli: a tracker CLI through net.retry(net.net_exe); a write retries connect errors only; exit != 0 raises."""
    from . import net, proc
    args = [str(x) for x in args]
    if DRY:
        print(f'DRYRUN: {exe} {tr_short(tr_quote(args))}')
        return None
    if not proc.which(exe):
        raise RuntimeError(f"tracker ({TYPE}): the '{exe}' CLI is not on PATH")
    h2, al = ' '.join(args[:2]), ' '.join(args)
    verb = ' '.join(args[:4 if args[1:2] == ['checklist'] else 2])   # 'task checklist item add'
    write = (re.search(r'(?i)\b(comment|create|add|edit|attach|upload|new)\b', verb) and not re.search(r'(?i)status', h2)) or \
        re.search(r'(?i)(^|\s)(-X|--method)\s+(POST|PUT|PATCH|DELETE)\b', al)
    r = net.retry(lambda: net.net_exe(exe, args), connect=bool(write))
    out = '\n'.join(x for x in (r.out, r.err) if x)
    if r.code and not re.search(r'(?i)no matching status', out):
        raise RuntimeError(f'tracker ({TYPE}): {exe} {h2} failed (exit {r.code}): {tr_short(out)}')
    return out


class TaskGone(RuntimeError):
    """A vendor's own answer that the task id does not exist (ClickUp: 401 'Team not authorized' for an unknown id)."""


GONE_RX = r'(?is)\b(task|issue|item|ticket)\b[^.\n]{0,30}\b(not found|does not exist|deleted)\b|no such (task|issue|item|ticket)|could not resolve to an? issue|\binvalid (task|issue|item) id\b'
AUTH_RX = r'(?i)\b40[13]\b|unauthori[sz]ed|forbidden|expired|authenticat|invalid (token|api.?key|credential)'


def task_gone(err):
    """A read error that says the task does not exist: a vendor TaskGone, or not-found wording without an auth error (an expired token is not gone)."""
    if isinstance(err, TaskGone):
        return True
    s = str(err or '')
    return bool(re.search(GONE_RX, s)) and not re.search(AUTH_RX, s)


def tr_json(out):
    """__TrJson: the JSON from the first { or [ on; None when none parses."""
    if not out:
        return None
    ix = [i for i in (out.find('{'), out.find('[')) if i >= 0]
    if not ix:
        return None
    try:
        return json.JSONDecoder().raw_decode(out[min(ix):])[0]   # a notice line after the answer is no part of it
    except ValueError:
        return None


def tr_temp(text):
    """Write text to a new temporary file and return its path."""
    from .os_ import new_temp_file
    f = new_temp_file()
    with open(f, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)
    return f


def tr_stub(i):
    return {'id': i, 'name': '', 'status': '', 'url': url(i), 'parent': None, 'assignees': [], 'subtasks': [], 'list': '', 'description': ''}


def tr_date(d):
    """__TrDate: epoch ms or a date -> UTC 'yyyy-MM-ddTHH:mm:ss'; '' when none."""
    import datetime as dt
    if d is None or d == '':
        return ''
    if re.match(r'^\d{10,}$', str(d)):
        return dt.datetime.fromtimestamp(int(d) / 1000, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')
    t = parse(d)
    return t.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S') if t else str(d)


def tr_prio(p):
    return {'1': 'urgent', '2': 'high', '3': 'normal', '4': 'low'}.get(str(p), p)


def tr_who(i, u):
    return {'id': '' if i is None else str(i), 'username': '' if u is None else str(u)}


def tr_sub(i, n, s, u):
    return {'id': i, 'name': n, 'status': s, 'url': u}


def tr_row(i, n, s, who):
    return {'id': i, 'name': n, 'status': s, 'assignees': who}


def tr_comment(u, d, t, i):
    return {'user': '' if u is None else str(u), 'date': tr_date(d), 'text': '' if t is None else str(t), 'id': '' if i is None else str(i)}


def tr_task(i, n, s, u, p, who, l, subs, d):
    return {'id': i, 'name': n, 'status': s, 'url': u, 'parent': p, 'assignees': who, 'list': l, 'subtasks': subs, 'description': d}


def tr_tags(o, tags):
    """Normalize tag list onto task dict o['tags'] (stripping blanks and status-prefixed labels)."""
    if o:
        lp = label_prefix().lower()
        o['tags'] = [str(t) for t in (tags or []) if str(t or '').strip() and not str(t).lower().startswith(lp)]
    return o


def tr_part_of(a):
    return f"Part of #{re.sub(r'^.*#', '', str(a['parent']))}\n\n" if a.get('parent') else ''


def tr_note(a):
    if a.get('text'):
        try:
            return add_comment(a['id'], f"{a['text']} (attached: {a.get('leaf')})")
        except Exception as ex:   # the file is up: a refused comment is not a refused attachment
            print(f"WARNING: tracker: {a.get('leaf')} is attached to {a['id']}, its comment was not added: {ex}", file=sys.stderr)


def cut(cap, more):
    """A task list that stopped at its cap says so: never taken as complete."""
    if more:
        print(f'WARNING: tracker list: cut at {cap} tasks, there may be more', file=sys.stderr)


def tr_ref(i):
    """__TrRef: 'owner/name#n' -> [repo, n]; a bare n -> [tracker.repo, n]."""
    m = re.match(r'^(?P<r>[^#\s]+)#(?P<n>\S+)$', str(i))
    if m:
        return [m['r'], m['n']]
    rp = tracker_repo()
    if not rp and not DRY:
        raise RuntimeError(f'tracker ({TYPE}): set "tracker": {{ "repo": "owner/name" }} in kit.local.json')
    return [rp or '<tracker.repo>', re.sub(r'^#', '', str(i))]


def tr_repo_of(lst):
    return lst if '/' in str(lst or '') else tr_ref('0')[0]


def tr_label_status(labels, closed):
    """Extract workflow status name from label-prefixed tags or fallback open/closed status."""
    if closed:
        return (statuses().get('closed') or [None])[0]
    lp = label_prefix()
    l = next((str(x) for x in (labels or []) if str(x).lower().startswith(lp.lower())), None)
    return l[len(lp):] if l else (statuses().get('open') or [None])[0]


def tr_is_closed(name):
    return status_is(name, 'closed')


def tr_issue(num, name, st, u, who, repo, body, sub):
    """__TrIssue: an issue -> tr_task; parent from 'Part of #n', subtasks from '- [ ] #n' / '- [ ] <repo>#n' lines (sub('n' | '<repo>#n') -> row)."""
    body = str(body or '')
    p = re.search(r'(?m)^Part of #(\d+)', body)
    subs = list(dict.fromkeys(s.lstrip('#') for s in re.findall(r'(?m)^\s*[-*] \[[ xX]\] ((?:[\w.-]+(?:/[\w.-]+)+)?#\d+)\b', body)))
    return tr_task(str(num), name, st, u, p.group(1) if p else None, who, repo, [sub(s) for s in subs], body)


def tr_none(i, what, change=None):
    """__TrNone: the local store .state/tracker-none/<id>.json; change(o) writes it."""
    d = kit_path('tracker-none', create=True)
    os.makedirs(d, exist_ok=True)
    write_log('calls', 'tracker-none', {'id': i, 'what': tr_short(what)})
    if not i:
        return None
    f = osp.join(d, re.sub(r'[^\w.-]', '_', i) + '.json')
    o = None
    if osp.isfile(f):
        try:
            o = json.loads(read_text(f) or 'null')
        except ValueError:
            o = None
    if change:
        if not o:
            o = {'id': i, 'name': '', 'status': '', 'parent': None, 'list': '', 'assignees': [], 'description': '', 'comments': []}
        change(o)
        write_atomic(f, json.dumps(o, indent=2, ensure_ascii=False))
    return o


def tr_none_all():
    """Return all task records stored in local tracker-none fallback directory."""
    from .status import read_json_files
    return [o for o in read_json_files(kit_path('tracker-none')) if isinstance(o, dict)]


def tr_none_note(o, t):
    """Append a comment dict with generated ID and timestamp onto local tracker-none task record o."""
    cs = list(o.get('comments') or [])
    cs.append({'user': os.environ.get('USERNAME') or os.environ.get('USER') or '', 'date': kit_stamp(), 'text': t,
               'id': f'c{len(cs) + 1}{uuid.uuid4().hex[:6]}'})
    o['comments'] = cs


def tr_os_full_name():
    """__TrOsFullName: the OS account's full name, else git user.name."""
    from .proc import run_exe
    n = ''
    try:
        if os.name == 'nt':
            r = run_exe('powershell', ['-NoProfile', '-Command', '(Get-LocalUser $env:USERNAME).FullName'], timeout=20)   # ref-ok: Windows' own shell reads the account's full name; param-ok: hang bound
            n = (r.out or '').strip() if not r.code else ''
        else:
            import pwd
            n = pwd.getpwnam(os.environ.get('USER', '')).pw_gecos.split(',')[0]
    except Exception:
        n = ''
    if not n:
        try:
            n = (run_exe('git', ['config', '--global', 'user.name'], timeout=20).out or '').strip()   # param-ok: hang bound
        except Exception:
            n = ''
    return str(n).strip()


def tr_can(cap):
    """__TrCan: a capability of the configured tracker (kitlib/crafty/parity.json caps)."""
    return adapters.has_cap('tracker', _ensure(), cap)


def tr_a(verb, a=None):
    """__TrA: the configured tracker's verb; ids (kit keys) resolved to native ids; labels add / remove default []."""
    _ensure()
    a = dict(a or {})
    ids = {str(a.get(x)) for x in ('id', 'parent') if a.get(x)}   # the caller's ids: get_task's memo keys
    if verb == 'labels':
        a.setdefault('add', [])
        a.setdefault('remove', [])
    if a.get('id'):
        a['key'], a['id'] = a['id'], hook('resolve_tracker_id')(str(a['id']), verb == 'url')   # key: the kit's id, for the stop check
    if a.get('parent'):
        a['parent'] = hook('resolve_tracker_id')(str(a['parent']), False)
    r = adapters.invoke('tracker', TYPE, verb, a)
    if not adapters.is_read('tracker', verb, a):   # again once the write landed: a view in between kept pre-write data
        for i in ids:
            clear_memo(i)
    return r


# ---- reads: url, task, tasks, comments, owner, mine
def url(task_id):
    """Get-TrackerUrl (once per id per process)."""
    k = f'{_ensure()}|{task_id}'
    if k not in _URLS:
        _URLS[k] = tr_a('url', {'id': task_id})
    return _URLS[k]


def _view(i):
    v = tr_a('view', {'id': i})
    if v and v.get('id'):
        hook('save_tracker_key')(v)
        _plain_markers(v)
        return v
    return tr_stub(i)


def _beat_memo(k):
    """A supervise beat's shared view file for type|id (KIT_API_BEAT: its sections and children; dropped at the beat's end); '' outside a beat."""
    b = os.environ.get('KIT_API_BEAT')
    return osp.join(kit_path('cache'), 'api-memo', b, _memo_name(k)) if b else ''


def _memo_name(k):
    return 'tracker-' + re.sub(r'[^\w.-]+', '_', k)[:80] + '.json'


def get_task(task_id, fresh=False):
    """Get-TrackerTask: memoized 90 s per type|id, and for a whole supervise beat across its processes (a task without a name is
    not kept) and supervise.apiCacheMinutes across beats (adapters.ttl_get); fresh=True refetches, except a view this beat
    already made (usage 12-21: one beat viewed a task twice, 121 calls)."""
    k = f'{_ensure()}|{task_id}'
    bf = _beat_memo(k)
    if fresh:
        _MEMO.pop(k, None)
    e = _MEMO.get(k)
    if e and time.time() - e[0] < 90:
        return e[1]
    with contextlib.suppress(OSError, ValueError):
        if bf and osp.isfile(bf):
            with open(bf, encoding='utf-8') as h:
                return json.load(h)
    if not fresh and (o := adapters.ttl_get(_memo_name(k))):   # an earlier beat's view (supervise.apiCacheMinutes)
        return o
    d0, v = read_text(_drop_stamp()), _view(task_id)
    if v and v.get('name'):
        _MEMO[k] = (time.time(), v)
        if read_text(_drop_stamp()) == d0:   # a write landed during the view: not kept across beats (stamp vs stamp: no clock mix)
            adapters.ttl_put(_memo_name(k), v)
        with contextlib.suppress(OSError, TypeError, ValueError):
            if bf:
                os.makedirs(osp.dirname(bf), exist_ok=True)
                with open(f'{bf}.{os.getpid()}.tmp', 'w', encoding='utf-8') as h:
                    json.dump(v, h, default=str)
                os.replace(f'{bf}.{os.getpid()}.tmp', bf)
    return v


def clear_memo(task_id=''):
    """Clear-TrackerMemo (a write: every live beat's shared view too, whoever writes)."""
    import glob
    k = f'{_ensure()}|{task_id}'
    _MEMO.pop(k, None)
    with contextlib.suppress(OSError):   # a view begun before it is not kept across beats (get_task)
        os.makedirs(osp.dirname(_drop_stamp()), exist_ok=True)
        with open(_drop_stamp(), 'w', encoding='utf-8') as h:
            h.write(f'{time.time_ns()} {os.getpid()}')   # each write a new text: get_task compares it, not times
    for f in glob.glob(osp.join(glob.escape(kit_path('cache')), 'api-memo', '*', glob.escape(_memo_name(k)))):
        with contextlib.suppress(OSError):
            os.remove(f)


def _drop_stamp():
    return osp.join(kit_path('cache'), 'api-memo', 'tracker-writes.stamp')


def _plain_markers(v):
    """Rewrite markdown description comments into plain marker syntax, storing descriptionRaw when altered."""
    if v.get('description') is None:
        return
    raw = str(v['description'])
    pl = from_markers(raw)
    if pl != raw:
        v['description'], v['descriptionRaw'] = pl, raw


_NO_STATUS = r'(?i)\b(no|unknown|invalid) (matching )?status\b|\bstatus(es)?\b[^.\n]{0,40}\b(not found|(does|do) not exist|invalid)\b|\bdoes not exist for the field .?status\b|\binvalid value\b[^.\n]{0,20}\bstatus\b'


def get_tasks(list_id='', status='', mine=None, strict=False):
    """Get-TrackerTasks: rows of a list in a status (every name of the role in the scope); no list: every trackerLists container.
    mine: kept for callers; the mine-only selection is select_mine(). A part that cannot be read is a warning; strict: it raises
    (a status name the list does not have is no lost part)."""
    _ensure()
    if not list_id:
        list_id = tracker_repo() if TYPE in ('github', 'gitlab') else str(setting('tracker.list', ''))
    if not list_id:
        tl_all = list(dict.fromkeys(x for x in (value('trackerLists', []) or []) if x))
        if tl_all:
            seen, err, ok, out = set(), None, 0, []
            for tl in tl_all:
                try:
                    for t in get_tasks(str(tl), status, strict=strict):
                        tk = str(t.get('id')) if t.get('id') else uuid.uuid4().hex
                        if tk not in seen:
                            seen.add(tk)
                            out.append(t)
                    ok += 1
                except Exception as e:
                    if strict:
                        raise
                    err = err or e
                    _warn(f'tracker list {tl} failed: {e}')
            if not ok and err:
                raise err
            return out
    rk = status_key(status)
    names = list(hook('role_names')(rk, list_id)) if rk in statuses() else [status]
    seen, err, ok, out = set(), None, 0, []
    for n in names:
        try:
            for t in tr_a('list', {'list': list_id, 'status': n, 'logical': status}) or []:
                tk = str(t.get('id')) if t and t.get('id') else uuid.uuid4().hex
                if t and tk not in seen:
                    seen.add(tk)
                    out.append(t)
            ok += 1
        except Exception as e:
            if strict and not re.search(_NO_STATUS, str(e)):
                raise
            err = err or e
            _warn(f"tracker list {list_id} '{n}' failed: {e}")
    if not ok and err and not strict:   # strict: only names the list does not have are left here
        raise err
    return out


def get_comments(task_id, strict=False):
    """Get-TrackerComments: sorted by date. strict: no list raises (unread is not "none there")."""
    cs = tr_a('comments', {'id': task_id})
    if strict and not isinstance(cs, list):
        raise RuntimeError(f'tracker: timed out or no answer reading the comments of {task_id}')   # transient: tried again
    return sorted([c for c in (cs if isinstance(cs, list) else []) if isinstance(c, dict)], key=lambda c: str(c.get('date') or ''))


def owner():
    """Get-TrackerOwner: tracker.owner, else the adapter's id for the OS full name ('' = unassigned)."""
    if _ST['owner'] is not None:
        return _ST['owner']
    o = str(setting('tracker.owner', ''))
    if not o and not DRY:
        name = tr_os_full_name()
        try:
            o = tr_a('owner', {'name': name})
        except Exception as e:
            _warn(f"tracker: could not resolve the task owner '{name}' ({e}); new tasks stay unassigned")
    _ST['owner'] = str(o or '').strip()
    return _ST['owner']


def me():
    """Get-TrackerMe (_kit/vendors/tracker_local.py): the login user's ids and names (verb owner all), else owner()."""
    if _ST['me'] is None:
        m = []
        if not DRY and _ensure() != 'command':
            try:
                r = tr_a('owner', {'all': True})
                m = r if isinstance(r, list) else [r]
            except Exception as e:
                _warn(f'tracker: the login user was not read ({e}): tracker.owner decides')
        if not [x for x in m if str(x or '').strip()]:
            m = [owner()]
        _ST['me'] = list(dict.fromkeys(str(x).strip() for x in m if str(x or '').strip()))
    return _ST['me']


def mine_only():
    """Test-TrackerMineOnly: tracker.mineOnly; unset: on, except type none."""
    v = setting('tracker.mineOnly', None)
    return _ensure() != 'none' if v is None or str(v) == '' else str(v).lower() != 'false'


def assigned(assignees, who=None):
    """Test-TrackerAssigned: rows ({id, username}) or names include one of who (default me())."""
    w = {str(x).lower() for x in (me() if who is None else who)}
    vals = []
    for x in assignees or []:
        vals += [x] if isinstance(x, str) else ([x.get('id'), x.get('username')] if isinstance(x, dict) else [])
    return any(v and str(v).lower() in w for v in vals)


def person(name):
    """Get-TrackerPerson: a named person's ids (the name + the adapter's id for it)."""
    if name in me():
        return me()
    out = [name]
    try:
        r = tr_a('owner', {'name': name})
        out += [x for x in (r if isinstance(r, list) else [r]) if x and str(x) not in me()]
    except Exception:
        pass
    return out


def select_mine(rows, all_=False, person_=''):
    """Select-TrackerMine: rows of a selection nobody narrowed: the login user's; all_ / mineOnly false: every row."""
    if all_ or (not person_ and not mine_only()):
        return rows
    who = [x for x in (person(person_) if person_ else me()) if x]
    if not who:
        _warn("tracker: the login user is unknown (tracker.owner in kit.local.json): no task counts as yours; 'all' lists everyone's")
        return []
    return [r for r in rows or [] if assigned(r.get('assignees'), who)]


# ---- writes: status, comments, outbox, tasks, description
_REPLAY: list = []   # the rows flush_outbox keeps, while it runs: it holds the file's lock


@contextlib.contextmanager
def _replaying(keep):
    _REPLAY.append(keep)
    try:
        yield
    finally:
        _REPLAY.pop()


def _outbox_add(op, i, arg, why, back='', **more):
    """more: was = the live status a status write was decided on, unread = it could not be read; kind = the kit comment's kind."""
    f = kit_path('outbox', create=True)
    line = json.dumps({'at': kit_stamp(), 'op': op, 'id': i, 'arg': arg, 'tracker': TYPE, 'tries': 0, 'why': why, **({'back': back} if back else {}), **{k: v for k, v in more.items() if v}},
                      ensure_ascii=False, separators=(',', ':'))
    if _REPLAY:   # a replayed write queued a further one (its parent's status)
        _REPLAY[-1].append(line)
    else:
        with locked(f):
            with open(f, 'a', encoding='utf-8') as fh:
                fh.write(line + '\n')
    _warn(f'tracker ({TYPE}): {op} {i} failed on the network ({why}): queued; bossy.py supervise replays it')
    return f'QUEUED {op} {i} (network; outbox replays it)'


@contextlib.contextmanager
def _replacing(i, kind, heading='', match=None):
    """The queued older texts of a kit comment (under a heading: that one's) go while a newer one is written; a write that fails puts them back."""
    from .markdown import head_text
    f = kit_path('outbox')
    if DRY or _REPLAY or f'"kind":{json.dumps(kind)}' not in (read_text(f) or ''):
        yield
        return

    def old(l):
        try:
            e = json.loads(l)
        except ValueError:
            return False
        return isinstance(e, dict) and e.get('kind') == kind and str(e.get('id')) == str(i) and (not heading or head_text(e.get('arg'), heading) and (not match or match({'text': e.get('arg')})))
    with locked(f):
        rows = [x for x in (read_text(f) or '').splitlines() if x.strip()]
        gone, left = [x for x in rows if old(x)], [x for x in rows if not old(x)]
        if left:
            write_atomic(f, '\n'.join(left) + '\n')
        elif rows:
            os.remove(f)
    try:
        yield
    except BaseException:
        if gone:
            with locked(f):
                write_atomic(f, '\n'.join(gone + [x for x in (read_text(f) or '').splitlines() if x.strip()]) + '\n')
        raise


def write(op, task_id, arg, call, back='', **more):
    """Execute tracker write call(), queuing to outbox on transient network failure."""
    from .net import transient
    from .stops import Stopped
    try:
        return call()
    except Stopped:   # never queued: its text holds the owner's words, which may read like a network error
        raise
    except Exception as e:
        if DRY or os.environ.get('KIT_NO_OUTBOX') == '1' or not transient(str(e)):
            raise
        return _outbox_add(op, task_id, arg, tr_short(str(e)), back, **more)


def flush_outbox(dry_run=False):
    """Replay queued tracker writes from outbox and return QUEUED / SENT / GAVE UP summary lines."""
    from .net import transient
    f, out = kit_path('outbox'), []
    if not osp.isfile(f):
        return out
    from .stops import Stopped
    keep, sent = [], {}   # sent: id -> the status this replay wrote
    with locked(f), _replaying(keep):
        rows = [x for x in (read_text(f) or '').splitlines() if x.strip()]

        def left(i):   # what the file holds once entry i is settled: a cut here repeats nothing
            if not dry_run and (keep or rows[i + 1:]):
                write_atomic(f, '\n'.join(keep + rows[i + 1:]) + '\n')
        for i, l in enumerate(rows):
            if i:
                left(i - 1)
            try:
                e = json.loads(l)
            except ValueError:
                e = None
            if not isinstance(e, dict) or not e:
                if dry_run:
                    keep.append(l)
                else:
                    with open(f + '.bad', 'a', encoding='utf-8') as fh:
                        fh.write(l + '\n')
                out.append(f"UNREADABLE outbox line{'' if dry_run else f' kept in {f}.bad'}: {tr_short(l)}")
                continue
            if dry_run:
                out.append(f"QUEUED {e.get('op')} {e.get('id')} since {e.get('at')} (tries {e.get('tries')}): {e.get('why')}")
                keep.append(l)
                continue
            age = (minutes_since(e.get('at')) or 0) / 60
            if e.get('op') == 'status' and age > 24:
                out.append(f"GAVE UP {e['op']} {e.get('id')} -> {e.get('arg')}: queued > 24 h ago (a person may have moved it)")
                continue
            try:
                if e.get('op') == 'comment' and _comment_there(e['id'], e['arg'], e.get('at')):
                    out.append(f"ALREADY THERE {e['op']} {e['id']} (queued {e.get('at')}): not sent again")
                    continue
                if e.get('op') == 'status':
                    if e['id'] in sent:   # the kit's own earlier row moved it, not a person
                        e['was'] = sent[e['id']]
                    w = _live_task(e['id']) if tr_can('view') else None
                    now = _moved_since(e, w)
                    if now:
                        out.append(f"DROPPED status {e['id']} -> {e['arg']} (queued {e.get('at')}): the task moved from '{e['was']}' to '{now}' since")
                        continue
                    st = _scope_role(e['arg'], str((w or {}).get('list') or ''))
                    if not st:
                        out.append(f"DROPPED status {e['id']} -> {e['arg']} (queued {e.get('at')}): its scope has no such status")
                        continue
                    r = hook('send_queued_status')(e['id'], st, '' if e.get('unread') and not e.get('was') else e.get('back') or '')   # decided unseen: only a usual step from where it is now
                    if not re.match(r'dropped|QUEUED', str(r or '')):
                        sent[e['id']] = st
                elif e.get('op') == 'kit-comment':
                    r = _set_kit_comment(e['id'], e['kind'], e['arg'])
                else:
                    r = _add_comment_raw(e['id'], e['arg'])
                if str(r).startswith('QUEUED'):   # its post failed again: kept as a row of its own
                    out.append(str(r))
                    continue
                out.append(f"SENT {e['op']} {e['id']} (queued {e.get('at')}): {tr_short(str(r if r is not None else ''))}")
            except Stopped as x:
                keep.append(l)
                out.append(f"QUEUED {e.get('op')} {e.get('id')} since {e.get('at')}: {x}")
            except Exception as x:
                e['tries'] = int(e.get('tries') or 0) + 1
                e['why'] = tr_short(str(x))
                login = bool(re.search(AUTH_RX, str(x))) and not task_gone(x) and age <= 7 * 24   # param-ok: a login is mended by a person
                if login or transient(str(x)) and e['tries'] < 20:
                    keep.append(json.dumps(e, ensure_ascii=False, separators=(',', ':')))
                    if login:
                        out.append(f"QUEUED {e['op']} {e['id']} since {e.get('at')}: the tracker refused the login ({e['why']}): kept, sent once the login works")
                else:
                    out.append(f"GAVE UP {e['op']} {e['id']} after {e['tries']} tries: {e['why']}{_given_up(f, e)}")
        if keep:
            write_atomic(f, '\n'.join(keep) + '\n')
        else:
            os.remove(f)
    return out


def _live_task(i):
    """The task as it is now; an empty answer raises as a lost network does."""
    clear_memo(i)
    t = get_task(i)
    if not any((t or {}).get(k) for k in ('name', 'status', 'list')):
        raise RuntimeError(f'tracker: timed out or no answer reading {i}')
    return t


def _scope_role(st, sc):
    """The role to set in a scope: failedReview falls back to inProgress; '' when the scope has no such status."""
    from . import steps
    has = lambda s: not sc or s not in statuses() or bool(list(hook('role_names')(s, sc)))
    if st == 'failedReview' and not has(st) and not status_off('inProgress') and steps.step('steps.tracker.failedReview') != 'off':
        st = 'inProgress'
    return st if has(st) else ''


def _moved_since(e, w):
    """The live status of a queued status write's task (w) when it is no longer the one the write was decided on, else ''."""
    now = str((w or {}).get('status') or '')
    if not e.get('was'):
        return ''
    same = now.lower() == str(e['was']).lower() or status_is(now, str(e['was'])) or status_is(now, str(e['arg']))
    return '' if not now or same else now


def _given_up(f, e):
    """A comment nobody will send again is kept beside the queue -> the words that name it."""
    if e.get('op') == 'status':
        return ''
    with open(f + '.gaveup', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(e, ensure_ascii=False, separators=(',', ':')) + '\n')
    return f"; its text is kept in {f}.gaveup: '{' '.join(str(e.get('arg') or '').split())[:80]}'"


def _comment_there(i, text, at=None):
    """The task already has this comment, written since it was queued at `at` (no date: it counts) (its letters and digits: trackers rewrite the markup): the call that queued it, or a cut replay, had sent it.
    A read that fails raises: unknown is not "not there"."""
    from .markdown import letters, md_to_plain
    clear_memo(i)
    forms = lambda t: (letters(t), letters(md_to_plain(t)))   # a link whose text is its address is posted as the address
    want, cs = forms(tr_text(text)), get_comments(i, strict=True)
    age = minutes_since(at) if at else None
    utc = lambda d: f'{d}Z' if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d', str(d or '')) else d   # tr_date: UTC without a zone
    since = lambda c: age is None or (a := minutes_since(utc(c.get('date')))) is None or a <= age + 5   # param-ok: clock slack
    return bool(want[0]) and any(set(forms(str(c.get('text') or ''))) & set(want) and since(c) for c in cs if isinstance(c, dict))


def _set_status_raw(i, status, scope=''):
    """__Set-TrackerStatus: the adapter write with the role's names in the scope."""
    clear_memo(i)
    k = status_key(status)
    nm = list(hook('role_names')(k, scope)) if k in statuses() else []
    return tr_a('status', {'id': i, 'status': nm[0] if nm else status, 'logical': status, 'names': nm})


def set_status(task_id, key, back='', deployed=''):
    """Set-TrackerStatus: a role or name; off roles, scope-less roles (failedReview: inProgress) and repeat writes skipped ('SKIPPED: ...'); promoted
    passes steps.policy.gates.promote; inTest needs a deploy record (task-items in_test_write)."""
    from . import steps
    raw, st = key, status_key(key)
    fix = st == 'failedReview' and steps.step('steps.tracker.failedReview') != 'off'   # a fix round: a tracker or scope without the role takes inProgress
    if fix and not statuses().get(st):
        st = 'inProgress'
    if status_off(st):
        skip = f'SKIPPED: {task_id} kept: the org has no {st} status'
        print(f'tracker: {skip}')
        return skip
    was, unread = None, None
    if not DRY and tr_can('view'):
        from .net import transient
        try:
            was = _live_task(task_id)
        except Exception as e:   # never set unseen: a lost read waits in the outbox (after the gates below), any other error is the answer
            if not transient(str(e)):
                raise
            was, unread = None, e
    sc = str((was or {}).get('list') or '')
    st = _scope_role(st, sc) or st
    st = hook('in_test_write')(task_id, raw, st, deployed, sc, True)
    if _scope_role(st, sc) != st:
        skip = f"SKIPPED: {task_id} kept '{(was or {}).get('status')}': scope {sc} has no {st} status (step skipped; crafty.py tracker roles {sc})"
        print(f'tracker: {skip}')
        return skip
    bad = hook('scope_status')(sc, st)
    if bad:
        raise RuntimeError(f'tracker: {task_id} not set: {bad}')
    skip = hook('status_write')(task_id, st, back, was)
    if skip:
        print(f'tracker: {skip}')
        return skip if str(skip).startswith('SKIPPED') else None
    if st == 'promoted' or status_is(st, 'promoted'):
        pg = hook('process_gate')('promote', {'task': task_id, 'status': st}) or {}
        if not pg.get('ok'):
            raise RuntimeError(f"tracker: {task_id} not set to {st}: {pg.get('why')}")

    def send():
        if unread:
            raise unread
        return _set_status_raw(task_id, st, sc)
    r = write('status', task_id, st, send, back, was=str((was or {}).get('status') or ''), unread=bool(unread))
    hook('complete_status_write')(task_id, st, r, was, back)
    return r


def _add_comment_raw(i, text):
    """__Add-TrackerComment."""
    clear_memo(i)
    return tr_a('comment', {'id': i, 'text': tr_text(text)})


def add_comment(task_id, text, kind='comment', keyed=False):
    """Add-TrackerComment: no id / empty text refused; code check per kind; queued on a network failure (keyed: a newer text of its kind drops it there)."""
    if not str(task_id or '').strip():
        raise ValueError('tracker comment: no task id (a tracker CLI would guess it from the branch name)')
    t = tr_text(text)
    if not str(t or '').strip():
        raise ValueError(f'tracker comment: empty text for {task_id} (a tracker CLI would open an editor): pass the text or -File')
    hook('assert_code')(kind, t, task_id)
    return write('comment', task_id, t, lambda: _add_comment_raw(task_id, t), kind=kind if keyed else '')


def comment_sig(text):
    """Normalize comment text to first 60 alphanumeric chars (excluding [kit:x] markers) for deduping."""
    from .markdown import letters
    return letters(re.sub(r'(?i)\\?\[kit:[^\]\\]*\\?\]', '', str(text or '')))[:60]


def head_comments(task_id, heading, match=None, strict=False):
    """Get-TrackerHeadComments: comments whose first line is the heading."""
    from .markdown import head_text
    return [c for c in get_comments(task_id, strict) if c.get('id') and head_text(c.get('text'), heading) and (not match or match(c))]


def _empty_kind(task_id, kind):
    return ValueError(f'tracker comment: empty {kind} text for {task_id} (a tracker CLI would open an editor): pass the text or -File')


def _cid(r):
    return r.get('id') if isinstance(r, dict) else None


def set_comment(task_id, kind, text, heading='', match=None):
    """Set-TrackerKitComment: ONE kit comment per kind: edit it, else post + delete the old, else post; heading: by heading."""
    from .os_ import temp_dir
    if heading:
        with locked(osp.join(temp_dir(), 'claude-kit-comment-' + re.sub(r'[^\w.-]', '_', f'{task_id}-{kind}'))):
            return set_head_comment(task_id, kind, text, heading, match)
    body = tr_text(str(text)).rstrip()
    if not body.strip():
        raise _empty_kind(task_id, kind)
    hook('assert_code')(kind, body, task_id)
    with _replacing(task_id, kind):
        return write('kit-comment', task_id, body, lambda: _set_kit_comment(task_id, kind, body), kind=kind)


def _set_kit_comment(task_id, kind, body):
    """set_comment's write: a network error raises (queued whole by the caller), so an unread comment is never taken for none."""
    from .net import transient
    from .paths import task_file
    edit, sig = tr_can('commentEdit'), comment_sig(body)

    def keep(cid):
        def ch(x):
            if cid:
                x['comments'][kind] = str(cid)
                x['comments'].pop(f'{kind}#text', None)
            else:
                x['comments'][f'{kind}#text'] = sig
        try:
            update_task_index(task_id, ch)
        except Exception:
            pass
    ix = (read_state(task_file(task_id)) or {}).get('comments')
    ix = ix if isinstance(ix, dict) else {}
    known, last = str(ix.get(kind) or ''), str(ix.get(f'{kind}#text') or '')
    if known and edit:
        try:
            clear_memo(task_id)
            return tr_a('comment-edit', {'id': task_id, 'comment': known, 'text': body})
        except Exception as e:
            if transient(str(e)):
                raise
            write_log('calls', 'comment-index-stale', {'task': task_id, 'kind': kind, 'error': str(e)})
    cs = get_comments(task_id, strict=True) if tr_can('comments') else []
    olds = [c for c in cs if c.get('id') and (re.search(r'(?i)\\?\[kit:' + re.escape(kind) + r'\\?\]\s*$', str(c.get('text') or '')) or (not known and comment_sig(c.get('text')) == (last or sig)))]   # no kept id: a run that died after the post
    old = olds[-1] if olds else None
    if old and edit:
        clear_memo(task_id)
        r = tr_a('comment-edit', {'id': task_id, 'comment': old['id'], 'text': body})
        keep(old['id'])
        return r
    r = add_comment(task_id, body, kind, keyed=True)
    cid, queued = _cid(r), str(r).startswith('QUEUED')
    if not cid and not queued:
        try:
            hits = [c for c in get_comments(task_id) if c.get('id') and comment_sig(c.get('text')) == sig]
        except Exception:
            hits = []
        cid = hits[-1]['id'] if hits else None
    keep(cid)
    if old and tr_can('commentDelete') and not queued:
        try:
            tr_a('comment-delete', {'id': task_id, 'comment': old['id']})
        except Exception as e:
            _warn(f"tracker ({TYPE}): superseded comment {old['id']} not deleted: {e}")
    return r


def set_head_comment(task_id, kind, text, heading='', match=None):
    """Set-TrackerHeadComment: the comment found by heading edited (extras deleted); text may be a callable run under the lock."""
    if callable(text):
        text = text()
    if not str(text or '').strip():
        return None
    body = tr_text(str(text)).rstrip()
    if not body.strip():
        raise _empty_kind(task_id, kind)
    hook('assert_code')(kind, body, task_id)
    if not adapters.ADAPTERS.get('tracker', {}).get(_ensure()) and not adapters.load('tracker', TYPE):
        raise RuntimeError(f"tracker: no adapter for type '{TYPE}'")
    with _replacing(task_id, kind, heading, match):
        return _set_head_comment(task_id, kind, body, heading, match)


def _set_head_comment(task_id, kind, body, heading, match):
    """set_head_comment's write."""
    from .markdown import letters, md_to_plain
    al = head_comments(task_id, heading, match, strict=tr_can('comments'))
    first, extra, cid, r = (al[0] if al else None), al[1:], None, None
    if first and tr_can('commentEdit'):
        clear_memo(task_id)
        r = tr_a('comment-edit', {'id': task_id, 'comment': first['id'], 'text': body})
        cid = first['id']
    elif al and not tr_can('commentDelete') and letters(al[-1].get('text')) == letters(md_to_plain(body)):
        return None
    else:
        r = add_comment(task_id, body, kind, keyed=True)
        if str(r).startswith('QUEUED'):
            return r
        ids = {c['id'] for c in al}
        try:   # posted: a lost read here is no failed write
            new = [c for c in head_comments(task_id, heading, match) if c['id'] not in ids]
        except Exception:
            new = []
        cid, extra = (new[-1]['id'] if new else None), al
    if extra and not tr_can('commentDelete'):
        _warn(f"tracker ({TYPE}): earlier '{heading}' comment(s) {', '.join(str(x['id']) for x in extra)} on {task_id} (the adapter cannot delete): remove by hand")
    elif extra:
        for x in extra:
            try:
                tr_a('comment-delete', {'id': task_id, 'comment': x['id']})
            except Exception as e:
                _warn(f"tracker ({TYPE}): duplicate '{heading}' comment {x['id']} on {task_id} not deleted: {e}")
    try:
        update_task_index(task_id, lambda ix: ix['comments'].__setitem__(kind, str(cid)) if cid else None)
    except Exception:
        pass
    return r


def product_bug_list(product):
    """tracker.bugListByProduct's list for a product code (HM, HM-API) or its naming.products name (any case); '' unmapped."""
    flat = lambda s: re.sub(r'[^a-z0-9]', '', str(s or '').lower())
    by = {flat(k): str(v) for k, v in (setting('tracker.bugListByProduct', {}) or {}).items() if v}
    code = str(product or '').split('-')[0]
    names = setting('naming.products', {}) or {}
    return next((by[c] for c in (flat(product), flat(code), flat(names.get(code.upper(), '') if isinstance(names, dict) else '')) if c and c in by), '') if by and code else ''


def default_list(bug=False, product=''):
    """A new task's list with no -List: a top-level [Bug]: tracker.bugListByProduct (product known), else tracker.bugList;
    then tracker.list, else the one trackerLists entry."""
    tl = list(dict.fromkeys(x for x in (value('trackerLists', []) or []) if x))
    bl = (product_bug_list(product) or setting('tracker.bugList', '')) if bug else ''
    return str(bl or setting('tracker.list', '')) or (str(tl[0]) if len(tl) == 1 and not tracker_repo() else '')


def new_task(list_id='', name='', description='', parent='', assignee='', priority='', new_task='', related=(), area=''):
    """New-TrackerTask: subtask text gaps refused; duplicate check (new_task='<why>' skips it, logged); assignee = owner()
    unless '-'; the kit table + naming key (task-items); parent synced."""
    sub = bool(parent and parent != '-')
    gap = list(hook('task_text_gaps')(name, description, True)) if sub else []
    name = hook('resolve_task_name')(name, parent, area, True)
    if gap:
        raise RuntimeError(f"tracker create refused: subtask '{name}' of {parent} lacks {', '.join(gap)} (templates.md task-description): crafty.py tracker create -Spec <json> (crafty.py \"task spec\")")
    if not list_id:   # a top-level [Bug] (tracker create -Spec / -Key): its product's bug list (owner dec-default)
        bug = not sub and str(hook('name_kind')(name).get('kind') or '').lower() == 'bug' if hook('name_kind') else False
        list_id = default_list(bug, area or (hook('name_meta')() or {}).get('key', ''))
    if new_task:
        write_log('calls', 'prior-override', {'what': f'task {name}', 'reason': new_task, **({'matched': [], 'parent': parent} if sub else {})})
    else:
        try:
            dup = similar_tasks(name, list_id, parent, related)
        except Exception as e:
            raise RuntimeError(f"tracker create: UNKNOWN: the duplicate check failed ({e}): retry, or -NewTask '<why it differs>'") from None
        if dup:
            write_log('calls', 'prior-refused', {'what': f'task {name}', 'found': dup[0]['id']})
            raise RuntimeError(f"tracker create refused: possible duplicate of {dup[0]['id']} {dup[0]['name']} (score {dup[0]['score']}): extend it (crafty.py tracker scope -Task {dup[0]['id']} -Add '<item>'), or -NewTask '<why it cannot be folded in>'")
    if not assignee:
        assignee = owner() or next(iter(me()), '')   # tracker.owner, else the login user
    if not assignee and sub:   # no owner known: the asker (the parent ask's first assignee) keeps the task, never unassigned
        try:
            a0 = next(iter((get_task(parent) or {}).get('assignees') or []), None)
            assignee = str((a0.get('id') or a0.get('username') or '') if isinstance(a0, dict) else a0 or '')
        except Exception:
            assignee = ''
    nm = hook('name_meta')() or {}
    if str(nm.get('key') or '').endswith('-000'):
        name = hook('resolve_task_name')(name, parent, area, False)
        nm = hook('name_meta')() or {}
    ds = tr_text(description)
    if nm:
        mt = dict(hook('shape_meta')({'parent': parent if sub else None}, str(nm.get('key') or '')) or {})
        from .log import who
        mt['run'] = who().get('run') or os.environ.get('KIT_RUN', '')
        ds = hook('set_task_meta')(ds, mt)
    nt = tr_a('create', {'list': list_id, 'name': name, 'description': to_markers(ds), 'parent': parent if sub else None,
                         'assignee': assignee if assignee and assignee != '-' else None, 'priority': priority_(priority)}) or {}
    hook('new_task_tags')(str(nt.get('id') or ''), parent if sub else '')
    if sub and nt.get('id'):
        hook('sync_tracker_parent')(str(nt['id']), resolve_status('open'), parent, True)
        if not DRY and nm:
            try:
                hook('update_parent_meta')(parent)
            except Exception as e:
                _warn(f'tracker: kit table of {parent} not updated: {e}')
    return nt


def priority_(p):
    """a word -> 1 (urgent) .. 4 (low); '' and 1-4 as given."""
    p = str(p or '').strip()
    if not p or re.match(r'^[1-4]$', p):
        return p
    n = {'urgent': 1, 'highest': 1, 'critical': 1, 'high': 2, 'normal': 3, 'medium': 3, 'low': 4, 'lowest': 4}.get(p.lower())
    if not n:
        raise ValueError(f"tracker create: priority '{p}' unknown: 1-4 or urgent / high / normal / low")
    return str(n)


priority = priority_


def _new_name_default(kind, topic, d):
    n, i = kind, 1
    while osp.exists(osp.join(d, f'{n}.md')):
        i += 1
        n = f'{kind}-{i}'
    return n


def set_description(task_id, text, resolved=False):
    """Set-TrackerDescription: empty refused; the kit table kept; the old text backed up (desc-backups/<id>/, 10 kept)."""
    global LAST_DESC_BACKUP
    nd = text if resolved else tr_text(text)
    if not str(nd or '').strip():
        raise ValueError(f'tracker describe {task_id}: empty text refused (it would wipe the description)')
    LAST_DESC_BACKUP = ''
    if not DRY:
        clear_memo(task_id)
        otk = get_task(task_id) or {}
        if not otk.get('name'):
            raise RuntimeError(f'tracker describe {task_id}: the old description cannot be read for its backup: nothing written')
        od = str(otk.get('description') or '')
        om = hook('task_meta')(od) or {}
        if om:
            nd = hook('set_task_meta')(nd, {} if hook('task_meta')(nd) else om)
        if od.strip() and od.replace('\r\n', '\n') != str(nd).replace('\r\n', '\n'):
            bd = osp.join(kit_path('desc-backups', create=True), re.sub(r'[^\w.-]+', '_', task_id))
            os.makedirs(bd, exist_ok=True)
            nn = hook('new_name')
            bf = osp.join(bd, f"{nn('desc', '', bd)}.md")
            with open(bf, 'w', encoding='utf-8', newline='') as fh:
                fh.write(od)
            for old in sorted((osp.join(bd, x) for x in os.listdir(bd) if x.endswith('.md')), key=osp.getmtime, reverse=True)[10:]:
                try:
                    os.remove(old)
                except OSError:
                    pass
            LAST_DESC_BACKUP = bf
    clear_memo(task_id)
    return tr_a('describe', {'id': task_id, 'text': to_markers(nd)})


def from_markers(text):
    """zero-width link markers and escaped \\<!-- back to <!-- kit:x -->."""
    if not text:
        return text
    t = re.sub(MARK_LINK_RX, lambda m: f'<!-- {unquote(m.group(1))} -->', text)
    return re.sub(r'(?i)\\*<!-- (/?kit:[^\r\n]*?) -->', r'<!-- \1 -->', t)


def to_markers(text):
    """a tracker with caps linkMarkers stores each marker as a zero-width link."""
    if not text or not adapters.has_cap('tracker', _ensure(), 'linkMarkers'):
        return text
    return re.sub(r'(?i)<!-- (/?kit:[^\r\n]*?) -->', lambda m: f'[\u200b](https://kit.invalid/m/{quote(m.group(1), safe="-_.~")})', from_markers(text))


def set_desc_section(desc, name, body, after=''):
    """Insert or replace a `<!-- kit:<name> -->` section block cleanly inside markdown description."""
    s, e = f'<!-- kit:{name} -->', f'<!-- /kit:{name} -->'
    block, d = f'{s}\n{body}\n{e}', str(desc or '').replace('\r\n', '\n')
    i = d.find(s)
    j = d.find(e, i) if i >= 0 else -1
    if i >= 0 and j > i:
        return d[:i] + block + d[j + len(e):]
    if s in d or e in d:   # one mark was deleted by hand: where the old section ends is not known
        print(f'WARNING: tracker: kit section {name}: one of its two marks is missing; the new section is added, remove the old text by hand',
              file=sys.stderr)
        d = d.replace(s, '').replace(e, '')
    ae = f'<!-- /kit:{after} -->'
    k = d.find(ae) if after else -1
    if k >= 0:
        p = k + len(ae)
        return d[:p] + f'\n\n{block}' + d[p:]
    lines, last, drx = d.split('\n'), 0, hook('doc_label_rx')()
    for x, ln in enumerate(lines):
        if drx and re.search(drx, ln, re.I):
            last = x + 1
        elif ln.strip():
            break
    return '\n\n'.join(p for p in ('\n'.join(lines[:last]).strip(), block, '\n'.join(lines[last:]).strip()) if p)


def line_key(line):
    """A text line without what a tracker changes when it stores it: escapes, emphasis, bullet sign, a bare URL as a link."""
    s = re.sub(r'\\([^\w\s]|_)', r'\1', re.sub(r'[`\u200b]', '', re.sub(r'^\s*[-*•] ', '- ', line)))
    s = re.sub(r'(?<!\w)(\*\*|\*|_(?!_))(?=\S)([^*]*?)(?<=\S)\1(?!\w)', r'\2', s)   # paired only: a_b, __init__ and D:\x stay
    return re.sub(r'\s+', ' ', re.sub(r'\[([^][]*)\]\((?:mailto:)?\1/?\)', r'\1', s)).strip()


def merge_text(base, live, new):
    """(new with the lines a person wrote into live since base, []); (None, those lines) when the kit changes the same ones, or moves a line he took out. base None (not known): a line of live that new lacks may be anybody's, so None."""
    def rows(text):
        out, gap = [], 0
        for ln in str(text or '').replace('\r\n', '\n').split('\n'):
            if ln.strip():
                out.append((line_key(ln), '\n' * gap + ln))
                gap = 0
            else:
                gap += 1
        return out
    lv, nw = rows(live), rows(new)
    if not lv:   # an emptied text is written again
        return str(new or ''), []
    if base is None and (left := [r.strip() for k, r in lv if k not in {k for k, _ in nw}]):
        return None, left
    bs = [k for k, _ in (lv if base is None else rows(base))]

    def edits(rs):
        out, same = [], {}
        for op, i, i2, j, j2 in difflib.SequenceMatcher(None, bs, [k for k, _ in rs], autojunk=False).get_opcodes():
            if op == 'equal':
                same.update(zip(range(i, i2), range(j, j2)))
            else:   # line for line: one edit each, the lines left over are added after them
                out += [(i + n, i + n + 1, rs[j + n:min(j + n + 1, j2)]) for n in range(i2 - i)]
                if j2 - j > i2 - i:
                    out.append((i2, i2, rs[j + i2 - i:j2]))
        return out, same
    kit, same = edits(nw)
    mine = [m for m in edits(lv)[0] if not any(m[:2] == k[:2] and [r[0] for r in m[2]] == [r[0] for r in k[2]] for k in kit)]
    clash = [m for m in mine if any(max(m[0], k[0]) < min(m[1], k[1]) for k in kit)]
    if clash:
        return None, [r.strip() for m in clash for _, r in m[2]] or ['a deleted line']
    out, i, todo = [], 0, sorted(kit + mine, key=lambda e: (e[0], e[1] > e[0]))   # at one place: the added lines, then the changed ones
    while i < len(bs) or todo:
        if todo and todo[0][0] <= i:
            a, b, rs = todo.pop(0)
            out += [(k, r, (a, b, rs) in mine) for k, r in rs]
            i = max(i, b)
        else:
            out.append((*nw[same[i]], False))
            i += 1
    was, his, kits, got = (collections.Counter(r[0] for r in rs) for rs in (rows(base) if base is not None else lv, lv, nw, out))
    for k in [k for k in got if got[k] > max(his[k], kits[k])]:   # both added it: the kit's stays
        for r in [r for r in out if r[0] == k and r[2]][:got[k] - max(his[k], kits[k])]:
            out.remove(r)
    if back := [r[1].strip() for r in out if his[r[0]] < min(was[r[0]], got[r[0]])]:
        return None, back
    return '\n'.join(r[1] for r in out).strip('\n'), []


def lost_lines(base, live, new, clash):
    """The lines of live that new drops and base did not hold, as one text (none: the clash lines merge_text named)."""
    known = {line_key(ln) for t in (base, new) for ln in str(t or '').split('\n')}
    out = [ln.strip() for ln in live.split('\n') if ln.strip() and line_key(ln) not in known] or clash
    return ' | '.join(ln[:200] + ('...' if len(ln) > 200 else '') for ln in out[:8]) + (f' (+{len(out) - 8} more)' if len(out) > 8 else '')


def one_line(text):
    """one line, '|' -> '/', never cut."""
    return re.sub(r'\s+', ' ', str(text or '')).replace('|', '/').strip()


def item_text(task_id, desc, urls=()):
    """'<id> · <plain words> · <URLs>' (links, MR refs and a status suffix out of the words)."""
    d = str(desc or '').replace('`', '')
    d = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', d)
    d = re.sub(r'(?i)https?://\S+', '', d)
    d = re.sub(r'(?<![\w-])[\w./-]+!\d+', '', d)
    d = re.sub(r'(?i)(?:\s+[–—-]\s*|\s*\()(?:merged|done|deployed|closed)\)?\s*$', '', d)
    d = re.sub(r'[\s·,;:–—-]+$', '', d)
    u = ' '.join(dict.fromkeys(x for x in ([urls] if isinstance(urls, str) else urls or []) if x))
    return ' · '.join(x for x in (task_id, one_line(d), u) if x)


def set_name(task_id, name):
    """Set-TrackerName (the kit key moves to the kit table first: task-items rename_name)."""
    name = hook('rename_name')(task_id, name)
    clear_memo(task_id)
    return tr_a('rename', {'id': task_id, 'name': name})


def set_assignee(task_id, who):
    """tracker update -Assignee: the one assignee of a task (the adapter's 'assign' verb; a command tracker without one: refused with it named)."""
    clear_memo(task_id)
    return tr_a('assign', {'id': task_id, 'assignee': str(who or '').strip()})


def move_task(task_id, parent='', list_id='', top=False):
    """Move-TrackerTask: under parent, to another list, or top-level; the kit table and both parents follow."""
    if not (parent or list_id or top):
        raise ValueError('tracker move: -Parent, -List or -NoParent')
    if top and parent:
        raise ValueError('tracker move: -Parent or -NoParent, not both')
    clear_memo(task_id)
    try:
        t0, why = get_task(task_id) or {}, ''
    except Exception as ex:
        t0, why = {}, f': {ex}'
    if not (t0.get('name') or DRY):   # the old parent would be unknown: its table and this task's parent line stay old
        raise RuntimeError(f'tracker move: {task_id} cannot be read, nothing moved{why}')
    old = str(t0.get('parent') or '')
    mv = tr_a('move', {'id': task_id, 'parent': parent, 'list': list_id, 'top': bool(top)})
    clear_memo(task_id)
    if (parent or top) and not DRY:
        m = hook('task_meta')(str(t0.get('description') or '')) or {}
        if m and str(m.get('parent') or '') != parent:
            t = get_task(task_id)
            if t:
                set_description(task_id, hook('set_task_meta')(str(t.get('description') or ''), hook('shape_meta')({'parent': parent, 'subtasks': t.get('subtasks')}, str(m.get('key') or ''))))
    if parent:
        hook('sync_tracker_parent')(task_id, '', parent, True)
    if old and old != parent:
        hook('sync_tracker_parent')('', '', old, False)
    return mv


def add_attachment(task_id, path, text=''):
    """Add-TrackerAttachment: a tracker without attach gets a comment naming the file."""
    if not osp.isfile(path):
        raise FileNotFoundError(f'tracker: no such file {path}')
    if not tr_can('attach'):
        return add_comment(task_id, f'{text} (file {osp.basename(path)} kept with the run: the tracker takes no attachments)'.strip())
    return tr_a('attach', {'id': task_id, 'file': path, 'text': text, 'leaf': osp.basename(path)})


_FULL_RX = (r'(?i)(?:HTTP|status|code|error)\W{0,3}413\b|payload too large|entity too large|file (?:is )?too large|storage (?:is )?full|'
            r'storage (?:limit|quota)|(?:size|upload|attachment|file) limit|exceeds? (?:the )?(?:max\w* )?(?:file |upload |attachment )?size')


_DRIVE_DONE = {}   # (key, path, mtime, size) -> url


_REPORT_RX = r'(?i)\.(md|markdown|html?|pdf|docx?|rtf)$'   # a report document; other files take attach_or_link's native route


def _drive_on():
    """Drive files are shared only to the org domain: reports.share domain:<d>."""
    return bool(re.match(r'^domain:.', str(setting('reports.share', '') or ''), re.I))


def _report_summary(path, text):
    """The report comment's summary: the caller's text cut at 1000 characters, else counts only (the report's own words may name a customer)."""
    t = str(text or '').strip()
    if len(t) > 1000:
        t = re.sub(r'\s+\S*$', '', t[:1000]) + ' ...'
    if t:
        return t
    ext = osp.splitext(path)[1].lstrip('.').lower()
    if not re.match(r'(md|markdown|html?)$', ext):
        return f'Report ({ext})'
    b = read_text(path) or ''
    return f"Report ({ext}): {len(re.findall(r'(?im)^#{1,6} |<h[1-6][ >]', b))} section(s), {len(b.splitlines())} line(s)"


def _drive_link(task_id, path, kind, key='', name=''):
    """The file on Drive (devtools evidence --type gdocs) -> (url, why); only under reports.share domain:<d>. name: its name there (a temp copy)."""
    import shutil
    from .paths import KITLIB
    from .proc import python_exe, run_exe
    sh, leaf, kind = str(setting('reports.share', '') or ''), osp.basename(path), kind.removeprefix('comment-')   # comment-code: the 'code' key
    if not _drive_on():
        return '', f"reports.share is '{sh or 'anyone (default)'}', Drive files are shared only to the org domain (ASK set reports.share domain:<org domain>)"
    st = os.stat(path)
    memo = (key, osp.abspath(path), st.st_mtime_ns, st.st_size) if key else None
    if memo in _DRIVE_DONE:   # devtools evidence uploads a new copy per call: one per key and file version
        return _DRIVE_DONE[memo], ''
    td = ''
    try:
        if name:
            td, leaf = osp.join(kit_path('tmp'), f'report-{uuid.uuid4().hex[:12]}'), name
            os.makedirs(td)
            path = shutil.copyfile(path, osp.join(td, name))
        r = run_exe(python_exe(), ['-X', 'utf8', osp.join(KITLIB, 'crafty', 'devtools.py'), 'evidence', f'{kind} {task_id}', osp.abspath(path), '--type', 'gdocs',   # param-ok: hang bound
                                   '--key', key or f'{task_id}:{kind}'] + (['--dry-run'] if DRY else []), timeout=300)
        said, dv = str(r.err or '').strip(), (str(r.out or '') + str(r.err or '')).strip()
        ans = next((l for l in reversed(str(r.out or '').splitlines()) if l.lstrip().startswith('{')), '')   # the answer is its output's last JSON line; notes go to stderr
        url = str(((((json.loads(ans) if ans else {}).get('files') or {}).get(leaf)) or {}).get('link') or '')
        if url and said:
            _warn(f'{leaf} is on Drive, with a note: {tr_short(said)}')
    except Exception as e:
        return '', f'Drive upload failed: {tr_short(str(e))}'
    finally:
        if td:
            shutil.rmtree(td, ignore_errors=True)
    if url and memo:
        _DRIVE_DONE[memo] = url
    return (url, '') if url else ('', f'Drive upload failed: {tr_short(dv)}')


def attach_or_link(task_id, path, text='', kind='comment', link='', native=True, key=''):
    """The one attach route: the tracker's attachment, else Drive + a comment with its link, else a comment naming why
    and link (the run folder or doc); the comment is always posted -> {'how': attached | drive | text, 'out', 'why'}.
    A report document with Drive on (owner 2026-12-23): on every tracker a summary + its Drive link, never the attachment."""
    if not osp.isfile(path):
        raise FileNotFoundError(f'tracker: no such file {path}')
    leaf, why, m = osp.basename(path), 'the tracker takes no attachments', ''
    one = kind == 'qa-result'   # one result comment per task on every route: edited, never one more per result
    say_on = lambda t: set_comment(task_id, kind, t) if one else add_comment(task_id, t, kind)
    if re.search(_REPORT_RX, leaf) and _drive_on() and _ensure() not in ('none', 'local'):   # no tracker: nothing leaves the machine
        say = _report_summary(path, text)
        name = f"report-{hash_text(key or f'{task_id}:{osp.abspath(path)}')[:8]}{osp.splitext(leaf)[1].lower()}"   # never the file's own name
        url, dwhy = _drive_link(task_id, path, kind, key, name)
        if url:
            return {'how': 'drive', 'out': say_on(f'{say} [Report]({url})'), 'why': ''}
        print(f'WARN tracker attach: {leaf} not linked to {task_id} ({dwhy}): summary comment posted', file=sys.stderr)
        return {'how': 'text', 'why': dwhy,
                'out': say_on(f"{say}\n\nThe report file could not be linked (the Drive upload failed): {link or 'kept with the run'}")}
    if native and tr_can('attach'):
        try:
            out = add_attachment(task_id, path, '' if one else text)
        except Exception as e:
            m = tr_short(str(e))
            why = 'tracker storage full or file too large' if re.search(_FULL_RX, m) else 'the tracker refused the attachment'
        else:
            lost = {}
            if one:
                try:
                    out = say_on(f'{text} (attached: {leaf})'.strip())
                except Exception as e:   # the file is up: a raise here would upload it again next run
                    print(f'WARN tracker attach: {leaf} is attached to {task_id}, its comment was refused: {tr_short(str(e))}', file=sys.stderr)
                    lost = {'commentFailed': True}   # the caller posts the comment again, never the file
            return {'how': 'attached', 'out': out, 'why': '', **lost}
    url, dwhy = _drive_link(task_id, path, kind, key)   # key: one upload shared by every task that posts the same file
    if not native and not url:   # docs.codeSink drive: a config gap, not an attach failure
        raise RuntimeError(f'tracker attach: {leaf} not on Drive: {dwhy}')
    if native:
        print(f"WARN tracker attach: {leaf} not attached to {task_id} ({why}{': ' + m if m else ''}){'' if url else '; ' + dwhy}: "
              f"{'Drive link' if url else 'text'} comment posted", file=sys.stderr)
    if url:
        return {'how': 'drive', 'out': say_on(f"{text + ' ' if text else ''}[{leaf}]({url})"), 'why': why}
    shown = leaf
    if re.search(_REPORT_RX, leaf):   # a report: its summary, never its own name
        text, shown = _report_summary(path, text), 'The report file'
    tail = f'{shown} could not be attached ({why})' + (f': {link}' if link else ': kept with the run')
    return {'how': 'text', 'out': say_on(f"{text}\n\n{tail}".strip()), 'why': f'{why}; {dwhy}'}


# ---- prior: check before creating (reuse an existing task, branch, MR or doc)
_STOP = {'the', 'and', 'for', 'with', 'from', 'into', 'when', 'that', 'this', 'not', 'are', 'was', 'has', 'have', 'its', 'all', 'can', 'via', 'per', 'but', 'more'}


def title_words(text):
    """Extract significant title keywords (dropping tags, task IDs, and filler words)."""
    t = re.sub(r'\[[^\]]*\]|\S*\d\S*', ' ', str(text or '').lower())
    return list(dict.fromkeys(w for w in re.split(r'[^a-z]+', t) if len(w) >= 3 and w not in _STOP))


def similar_tasks(name, list_id='', parent='', related=(), skip=()):
    """score = 2 x shared key words (2+) / both titles' words, over tracker.duplicateScore -> [{id, name, score, status, assignees}]."""
    from .params import param
    mine = title_words(name)
    if not mine:
        return []
    c = {}
    if not parent or parent == '-' or hook('group_parent')((get_task(parent) or {}).get('name')):   # a group is no wave: its list is searched
        for st in [k for k in statuses() if k != 'closed']:   # onHold too: a held task is open work a new one may duplicate
            for x in get_tasks(list_id, st, strict=True):   # an unread part may hold the double
                c[str(x.get('id'))] = x
    for i in [x for x in [parent, *(related or [])] if x and x != '-']:
        v = get_task(i) or {}
        if i != parent and v.get('name'):
            c[i] = v
        for s in v.get('subtasks') or []:
            if not status_is(str(s.get('status') or ''), 'closed'):
                c[str(s.get('id'))] = s
    mn = float(param('tracker.duplicateScore'))

    def pfx(t):
        m = re.match(r'^(.{3,}?)(\s[—–-]\s|:\s|\]\s)', str(t or ''))
        return ' '.join(title_words(m.group(1))) if m else None
    my_p, out = pfx(name), []
    for x in c.values():
        if str(x.get('id')) in [str(s) for s in skip] or str(x.get('id')) == parent:
            continue
        w, me2 = title_words(x.get('name')), mine
        if my_p and pfx(x.get('name')) == my_p:
            pw = my_p.split(' ')
            w2, m3 = [y for y in w if y not in pw], [y for y in mine if y not in pw]
            if len(w2) >= 2 and len(m3) >= 2:
                w, me2 = w2, m3
        n = len([y for y in w if y in me2])
        sc = 2 * n / max(4, len(w) + len(me2))   # both titles' words count: a 2-word title inside a long one is no 1.0 match
        if n >= 2 and sc >= mn:
            out.append({'id': str(x.get('id')), 'name': x.get('name'), 'score': round(sc, 2), 'status': str(x.get('status') or ''), 'assignees': x.get('assignees') or []})
    return sorted(out, key=lambda r: -r['score'])


def prior_weight(hit, own_assignees):
    """Why a similar task is no duplicate in flight ('' = it is one): closed or shipped, or only another person's."""
    if status_is(str(hit.get('status') or ''), ['closed', 'promoted', 'inTest']):
        return f"status {hit.get('status')}"
    who = [v for x in own_assignees or [] for v in ([x] if isinstance(x, str) else [x.get('id'), x.get('username')] if isinstance(x, dict) else []) if v]
    return "another person's" if who and hit.get('assignees') and not assigned(hit['assignees'], who) else ''


def sibling_tasks(task_id):
    """Find sibling launch-group tasks from 14-day launch history for current KIT_RUN -> {wave, tasks}."""
    from .status import read_json_files
    ids_out, wave = [], False
    for rec in read_json_files(kit_path('launches'), max_age_hours=14 * 24):
        if not isinstance(rec, dict):
            continue
        if os.environ.get('KIT_RUN') and str(rec.get('run') or '') != os.environ['KIT_RUN']:
            continue
        at = rec.get('areaTasks')
        ids = [str(v) for v in at.values()] if isinstance(at, dict) else []
        if len(ids) < 2 or task_id not in ids:
            continue
        wave = True
        ids_out += [x for x in ids if x and x != task_id and x not in ids_out]
    return {'wave': wave, 'tasks': ids_out}


def assert_prior(task_id, repo='', what='', override='', reuse=''):
    """the prior-work gate (crafty.py prior first); own / sibling refs of a wave are INFO; override logged."""
    from .params import param
    from .paths import task_file
    if not task_id:
        return
    p = (read_state(task_file(task_id)) or {}).get('prior') or {}
    age = minutes_since(p.get('at'))
    try:
        fresh = age is not None and age / 60 < float(param('prior.validHours'))
    except ValueError:
        fresh = False
    if not fresh and not override:
        raise RuntimeError(f'{what} refused: run crafty.py prior -Task {task_id} first (check before create)')
    found = [f for f in (p.get('found') or []) if f and f.get('kind') not in ('', None, 'doc', 'qa') and not (reuse and (
        (f.get('kind') == 'branch' and re.sub(r'^origin/', '', str(f.get('ref') or '')) == reuse) or reuse in (f.get('branches') or [])))]
    sib = sibling_tasks(task_id) if found else {'wave': False, 'tasks': []}
    own = [f for f in found if f.get('tagged') or (f.get('kind') == 'task' and str(f.get('ref')) in sib['tasks'])] if sib['wave'] else []
    last = lambda r: re.split(r'[\\/]', str(r or ''))[-1]
    hit = [f for f in found if f not in own and (f.get('kind') == 'task' or not f.get('repo') or not repo or last(f.get('repo')) == last(repo))]
    if override:
        lf = {'task': task_id, 'what': what, 'reason': override}
        if fresh:
            lf['matched'] = [{'kind': f.get('kind'), 'ref': f.get('ref'), 'tagged': bool(f.get('tagged'))} for f in hit]
        write_log('calls', 'prior-override', lf)
        return
    for f in own:
        who_ = f"task {task_id}'s own {f.get('kind')}" if f.get('tagged') else 'a sibling task of its run'
        print(f"INFO {what}: {who_} {f.get('ref')}: another area of the wave (reuse it if it is yours)", file=sys.stderr)
    for f in [f for f in found if f.get('tagged') and f not in hit and f not in own]:
        print(f"INFO {what}: paired {f.get('kind')} {f.get('ref')} (task {task_id}, another repo)", file=sys.stderr)
    if hit:
        write_log('calls', 'prior-refused', {'task': task_id, 'what': what, 'found': f"{hit[0].get('kind')} {hit[0].get('ref')}"})
        refs = '; '.join(f"{f.get('kind')} {f.get('ref')} {f.get('title') or ''}" for f in hit)
        raise RuntimeError(f"{what} refused: already exists: {refs}: reuse it (a task: crafty.py tracker scope -Task <id> -Add '<item>'), or rerun with -Override '<why>'")


# ---- moved: the ask bugs now in ask_bugs.py, loaded on first use (no import cycle)
_MOVED = {'_kit.ask_bugs': ('add_ask_bug', 'bug_collector', 'bug_norm', 'bug_sig_in', 'defect_sigs', 'failed_checks', 'qa_bug')}


def __getattr__(name):
    """old `tracker.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
