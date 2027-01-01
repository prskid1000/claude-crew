"""tracker-clickup (_kit/vendors/tracker_clickup.py): ClickUp as the kit tracker through the clickup CLI (tracker.type
clickup; tracker.list = the list id of new tasks; tracker.statuses = the list's status names; tracker.workspace = the workspace
id for a list move, else the CLI's config). REST v2/v3 for what the CLI lacks, with the CLI's stored token (never printed).
HTTP 429: net.retry (CLI) and net.http (REST) wait it out.
Sections: L18-154 helpers · L157-503 tracker
Usage: imported by _kit.tracker.init when tracker.type is clickup (registers itself). Exit codes: none (library)."""
import os, re, sys
import os.path as osp
from urllib.parse import quote

from .. import adapters
from .. import tracker as T
from ..config import setting

API = 'https://api.clickup.com/api/v2'


# ---- helpers: member ids, the stored token, REST
def _cli(*args):
    try:
        out = T.tr_cli('clickup', list(args))
        return re.sub(r'\s*^---\r?\nQuick actions:\r?\n(?:[ \t]+\S.*(?:\n|\Z))*\s*', '\n', out, flags=re.M).strip() if out else out   # the CLI's tips hid its result line
    except RuntimeError as e:   # an unknown or cut id ('6d9r') answers 401 Team not authorized: no token fault (2026-12-08 devy)
        if 'Team not authorized' not in str(e):
            raise
        ids = [str(x) for x in args[1:3] if re.fullmatch(r'[A-Za-z0-9]{1,30}', str(x))]
        try:   # the same text means a token without workspace access: gone only when the token still reads its teams
            rest('GET', f'{API}/team', None, 'token check')
        except RuntimeError:
            raise e from None
        raise T.TaskGone(f"{e} -> ClickUp says 401 'Team not authorized' for a task id it does not know: check the full id"
                         f"{' (' + ids[0] + '?)' if ids else ''}, e.g. from the branch CU-<id> or the task URL; the token is fine when other calls work") from None


def _err(m):
    print(m, file=sys.stderr)


def member_id(who):
    """__TrClickupMemberId: a member's id by username or email (a real read even in a dry run)."""
    if not who:
        return None
    dry, T.DRY = T.DRY, False
    try:
        rows = T.tr_json(_cli('member', 'list', '--json')) or []
    finally:
        T.DRY = dry
    m = next((x for x in rows if x and (x.get('username') == who or (x.get('email') and x.get('email') == who))), None)
    return str(m['id']) if m else None


def _cred_read(target):
    """Windows Credential Manager generic credential's secret (_kit/os_.py credread); '' when none."""
    if os.name != 'nt':
        return ''
    import ctypes
    from ctypes import wintypes

    class CRED(ctypes.Structure):
        _fields_ = [('Flags', wintypes.DWORD), ('Type', wintypes.DWORD), ('TargetName', wintypes.LPWSTR), ('Comment', wintypes.LPWSTR),
                    ('LastWritten', wintypes.FILETIME), ('CredentialBlobSize', wintypes.DWORD), ('CredentialBlob', ctypes.POINTER(ctypes.c_char)),
                    ('Persist', wintypes.DWORD), ('AttributeCount', wintypes.DWORD), ('Attributes', ctypes.c_void_p),
                    ('TargetAlias', wintypes.LPWSTR), ('UserName', wintypes.LPWSTR)]
    p = ctypes.POINTER(CRED)()
    adv = ctypes.WinDLL('advapi32') if os.name == 'nt' else None   # other OS: no Credential Manager
    if not adv or not adv.CredReadW(target, 1, 0, ctypes.byref(p)):
        return ''
    try:
        b = ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize)
        try:
            return b.decode('utf-16-le') if len(b) % 2 == 0 and b[1:2] == b'\x00' else b.decode('utf-8')
        except UnicodeDecodeError:
            return b.decode('utf-8', 'replace')
    finally:
        adv.CredFree(p)


def token():
    """__TrClickupToken: CLICKUP_API_TOKEN, else the CLI's keyring entry clickup-cli:api_token (Windows only)."""
    t = os.environ.get('CLICKUP_API_TOKEN', '')
    if t:
        return t
    if os.name != 'nt':
        raise RuntimeError('tracker (clickup): no CLICKUP_API_TOKEN (the CLI keyring is read on Windows only)')
    t = _cred_read('clickup-cli:api_token')
    if not t:
        raise RuntimeError('tracker (clickup): no stored token (clickup auth status; the owner logs in, never an agent)')
    return t


def workspace(verb):
    """__TrClickupWorkspace: tracker.workspace, else the CLI's config.yml workspace."""
    ws = str(setting('tracker.workspace', ''))
    if not ws:
        cf = osp.join(osp.expanduser('~'), '.config', 'clickup', 'config.yml')
        if osp.isfile(cf):
            for l in (T.read_text(cf) or '').splitlines():
                if re.match(r'(?i)^workspace:', l):
                    ws = re.sub(r'["\']', '', re.sub(r'(?i)^workspace:\s*', '', l))
                    break
    if not ws:
        raise RuntimeError(f'tracker (clickup) {verb}: no workspace id (tracker.workspace in kit.local.json)')
    return ws


def rest(method, url, body, what):
    """net.http with the token; a failure raises 'tracker (clickup) <what>: <error>' (the ps1 turned its warning into a throw)."""
    from .. import host, net
    host.LAST_FAILED, host.LAST_ERROR = False, ''
    n = host.fails()
    o = net.http(method, url, body, {'Authorization': token()})
    if host.fails() != n:
        raise RuntimeError(f'tracker (clickup) {what}: {host.LAST_ERROR}')
    return o


def assign(a):
    """tracker update -Assignee: the one assignee (the others come off, as on gitlab / jira)."""
    who = str(a['assignee'])
    uid = who if re.match(r'^\d+$', who) else member_id(who)
    if not uid:
        raise RuntimeError(f"tracker (clickup) assign: no member '{who}'")
    old = [str(x['id']) for x in _view_json(a['id']).get('assignees') or [] if isinstance(x, dict) and x.get('id') and str(x['id']) != str(uid)]   # the raw answer: the view keeps names only
    return _cli('task', 'edit', a['id'], '--assignee', uid, *(['--remove-assignee', ','.join(old)] if old else []))


def describe(i, text):
    """__TrClickupDescribe: over 8000 chars by REST (markdown_content): a long command line fails on Windows."""
    if len(text) <= 8000:
        return _cli('task', 'edit', i, '--markdown-description', text)
    if T.DRY:
        print(f'DRYRUN: PUT {API}/task/{i} markdown_content ({len(text)} chars)')
        return None
    rest('PUT', f'{API}/task/{i}', {'markdown_content': text}, f'describe {i}')
    return f'described {i}'


def comment(i, cid, text):
    """__TrClickupComment: plain text; over 8000 chars by REST; cid = edit that comment."""
    from ..markdown import md_to_plain
    pt = md_to_plain(text)
    if len(pt) <= 8000:
        dash = ['--'] if pt.startswith('-') else []   # a bullet list is text, not an option
        return _cli(*(['comment', 'edit', cid, *dash, pt] if cid else ['comment', 'add', i, *dash, pt]))
    m, u, b = ('PUT', f'comment/{cid}', {'comment_text': pt}) if cid else ('POST', f'task/{i}/comment', {'comment_text': pt, 'notify_all': False})
    if T.DRY:
        print(f'DRYRUN: {m} {API}/{u} comment_text ({len(pt)} chars)')
        return None
    o = rest(m, f'{API}/{u}', b, f'comment {i}')
    return f'edited comment {cid}' if cid else o


def _view_json(i):
    return T.tr_json(_cli('task', 'view', i, '--json')) or {}


# ---- tracker: the adapter verbs
def dependencies(a, v=''):
    """REST v2 dependency: task_id waits on depends_on; on = ids to add (missing only), off = ids to remove -> what it waits on now."""
    have = [str(d.get('depends_on')) for d in (_view_json(a['id']).get('dependencies') or []) if str(d.get('task_id')) == a['id']]
    for on in [x for x in a.get('on') or [] if x and x not in have]:
        if T.DRY:
            print(f"DRYRUN: POST {API}/task/{a['id']}/dependency depends_on={on}")
            continue
        rest('POST', f"{API}/task/{a['id']}/dependency", {'depends_on': on}, f"dependency {a['id']} -> {on}")
        have.append(on)
    for off in [x for x in a.get('off') or [] if x in have]:
        if T.DRY:
            print(f"DRYRUN: DELETE {API}/task/{a['id']}/dependency depends_on={off}")
            continue
        rest('DELETE', f"{API}/task/{a['id']}/dependency?depends_on={quote(str(off), safe='')}", None, f"dependency {a['id']} -x {off}")
        have.remove(off)
    return have


def labels(a, v=''):
    """Add and remove ClickUp tags on task a['id']."""
    for meth, ls in (('POST', a.get('add') or []), ('DELETE', a.get('remove') or [])):
        for l in [x for x in ls if x]:
            u = f"{API}/task/{a['id']}/tag/{quote(str(l).lower(), safe='-_.~')}"
            if T.DRY:
                print(f'DRYRUN: {meth} {u}')
                continue
            rest(meth, u, {}, f'tag {meth} {l}')


def tag_prune(a, v=''):
    """Space tags of the lists' spaces; each counted live (closed, subtasks, archived too) right before its delete."""
    from .. import host, net
    au, ws = {'Authorization': token()}, workspace('tags prune')
    sps = list(dict.fromkeys(x for x in (str(((net.http('GET', f'{API}/list/{l}', None, au) or {}).get('space') or {}).get('id') or '') for l in a.get('lists') or []) if x))
    if not sps:
        raise RuntimeError('tracker (clickup) tags prune: no space (tracker.list, trackerLists or -List)')
    from .tracker_rest import tag_prune_rows
    out = []
    for sp in sps:
        have = [str(t.get('name')) for t in ((net.http('GET', f'{API}/space/{sp}/tag', None, au) or {}).get('tags') or [])]

        def count(t, sp=sp):
            n = 0
            for ar in ('false', 'true'):
                host.LAST_ERROR = ''
                r = net.http('GET', f"{API}/team/{ws}/task?space_ids%5B%5D={sp}&tags%5B%5D={quote(t.lower(), safe='-_.~')}&include_closed=true&subtasks=true&archived={ar}&page=0", None, au)
                if r is None or r.get('tasks') is None:
                    raise RuntimeError(host.LAST_ERROR or 'no tasks field')
                n += len(r['tasks'])
            return n
        out += tag_prune_rows(sp, have, a.get('names') or [], count,
                              lambda t, sp=sp: rest('DELETE', f"{API}/space/{sp}/tag/{quote(t, safe='-_.~')}", {'tag': {'name': t}}, 'tag delete'))
    return out


def view(a, v=''):
    """Fetch ClickUp task details mapped to canonical task shape."""
    j = _view_json(a['id'])
    if not j.get('id'):
        return None
    subs = [T.tr_tags(T.tr_sub(s['id'], s.get('name'), str((s.get('status') or {}).get('status') or ''), T.url(s['id'])), [t.get('name') for t in s.get('tags') or []]) for s in j.get('subtasks') or [] if s]
    who = [u.get('username') or u.get('id') for u in j.get('assignees') or [] if u]
    return T.tr_tags(T.tr_task(j['id'], j.get('name'), str((j.get('status') or {}).get('status') or ''), j.get('url') or T.url(j['id']), j.get('parent'), who,
                               str((j.get('list') or {}).get('id') or ''), subs, str(j.get('markdown_description') or j.get('description') or '')),
                     [t.get('name') for t in j.get('tags') or []])


def status(a, v=''):
    """Update ClickUp task status using the first candidate status accepted by ClickUp."""
    names = [n for n in a.get('names') or [] if n] or [a.get('status')]
    for n in names:
        out = _cli('status', 'set', n, a['id'])
        if not re.search(r'(?i)no matching status', str(out or '')):
            return out
    if not T.DRY:
        nl = "' / '".join(str(n) for n in names)
        raise RuntimeError(f"tracker (clickup): no status '{nl}' on the list of task {a['id']} (crafty.py tracker roles <list id>; tracker.statusMap.<list id>.{a.get('logical')} in kit.local.json)")


def statuses(a, v=''):
    o = rest('GET', f"{API}/list/{a.get('scope')}", None, 'statuses') or {}
    rows = sorted([s for s in o.get('statuses') or [] if s.get('status')], key=lambda s: int(s.get('orderindex') or 0))
    return [{'name': str(s['status']), 'type': str(s.get('type') or '')} for s in rows]


def comments(a, v=''):
    out = _cli('comment', 'list', a['id'], '--json')
    cs = T.tr_json(out)
    if cs is None and not T.DRY and not re.search(r'(?i)^\s*null\s*$|\bno comments\b', str(out or '')):
        raise RuntimeError(f"tracker: timed out or no answer reading the comments of {a['id']}")   # unread is not "none there"
    return [T.tr_comment((c.get('user') or {}).get('username'), c.get('date'), c.get('comment_text'), c.get('id')) for c in cs or [] if c]


def files(a, v=''):
    """Comment attachments and images (the CLI's comment list drops them): REST comment parts -> [{name, url, comment}]."""
    page = lambda u: [c for c in ((rest('GET', u, None, 'files') or {}).get('comments') or []) if isinstance(c, dict)]
    cs, q = [], ''
    for _ in range(40):   # 25 per page, newest first: start + start_id name the next
        got = page(f"{API}/task/{a['id']}/comment{q}")
        cs += got
        if len(got) < 25:
            break
        q = f"?start={got[-1].get('date')}&start_id={got[-1].get('id')}"
    cs += [r for c in list(cs) if int(c.get('reply_count') or 0) for r in page(f"{API}/comment/{c.get('id')}/reply")]   # threaded replies
    out = []
    for c in cs:
        for p in (c.get('comment') or [] if isinstance(c, dict) else []):
            f = (p.get('attachment') or p.get('image')) if isinstance(p, dict) else None
            if isinstance(f, dict) and f.get('url'):
                out.append({'name': str(f.get('title') or f.get('name') or p.get('text') or ''), 'url': str(f['url']), 'comment': str(c.get('id') or '')})
    return out


def create(a, v=''):
    """A subtask lives in its parent's list; one subtask level (a parent that is a subtask -> its top-level parent)."""
    lid, pj = a.get('list'), None
    if a.get('parent') and not T.DRY:
        try:
            pj = _view_json(a['parent'])
        except Exception:
            if not lid:
                raise
    plid = str((pj.get('list') or {}).get('id') or '') if pj else ''
    up, asked, desc = 0, pj or {}, str(a.get('description') or '')
    while pj and pj.get('parent') and up < 5:
        _err(f"WARNING: tracker: parent {a['parent']} is a subtask of {pj['parent']} (ClickUp nests one level): the new task goes under {pj['parent']}")
        a['parent'] = str(pj['parent'])
        pj = _view_json(a['parent'])
        plid = str((pj.get('list') or {}).get('id') or '')
        up += 1
    if up and T.hook('group_parent')(pj.get('name')):   # a feature that is itself a subtask: name it in the text
        desc = f"**Feature:** {asked.get('name')} {asked.get('url') or T.url(asked.get('id'))}\n\n{desc}"
    if plid and lid and plid != lid:
        _err(f"WARNING: tracker: parent {a['parent']} is in list {plid}, not {lid}: the subtask goes to list {plid}")
    if plid:
        lid = plid
    if not lid and not T.DRY:
        raise RuntimeError('tracker (clickup) create: no list: pass -List <id> or -Parent <id>, or set tracker.list (the default list id, or one trackerLists entry) in kit.local.json')
    long_ = len(desc) > 8000
    c = ['task', 'create', '--list-id', lid, '--name', a.get('name')] + ([] if long_ else ['--markdown-description', desc]) + ['--json']
    as_ = a.get('assignee')
    if a.get('priority'):
        c += ['--priority', a['priority']]
    if as_ and not re.match(r'^\d+$', str(as_)):
        try:
            as_ = member_id(as_)
        except Exception as e:
            T._warn(f'tracker: member lookup failed ({e})')
            as_ = None
        if not as_:
            _err(f"WARNING: tracker: no ClickUp member '{a.get('assignee')}' (clickup member list): task unassigned (assigned=false)")
    if as_:
        c += ['--assignee', as_]
    if T.DRY:
        _cli(*(c + (['--parent', a['parent']] if a.get('parent') else [])))
        if long_:
            describe('<new>', desc)
        return {'id': '<new>', 'url': '', 'assigned': bool(as_)}
    if a.get('parent'):
        try:
            t = T.tr_json(_cli(*(c + ['--parent', a['parent']])))
        except Exception as e:
            from ..net import transient
            got = 'UNKNOWN whether it was made: look under the parent before a second try' if transient(str(e)) else 'nothing created'
            raise RuntimeError(f"tracker (clickup) create: subtask of {a['parent']} failed, {got}: {e}") from None
    else:
        t = T.tr_json(_cli(*c))
    if not isinstance(t, dict) or not t.get('id'):
        return None
    if long_:
        try:
            describe(t['id'], desc)
        except Exception as e:
            _err(f"WARNING: tracker: task {t['id']} created without its description ({e}): crafty.py tracker describe {t['id']} -File <description>")
    return {'id': t['id'], 'url': t.get('url') or T.url(t['id']), 'assigned': bool(as_)}


def move(a, v=''):
    """-List = REST v3 home-list move, -Parent = REST v2 PUT {parent}; top-level: the API cannot."""
    if a.get('top'):
        raise RuntimeError('tracker (clickup) move: the API cannot make a subtask top-level (parent null is refused): do it in the app')
    lid = str((_view_json(a['id']).get('list') or {}).get('id') or '')
    tl = str(a['list']) if a.get('list') else lid
    plid = str((_view_json(a['parent']).get('list') or {}).get('id') or '') if a.get('parent') else ''
    if plid and tl and plid != tl:
        raise RuntimeError(f"tracker (clickup) move: {a['id']} is in list {tl}, {a['parent']} in list {plid}: a subtask lives in its parent's list (-List {plid} moves it first; to keep its list, link it in the parent's Items)")
    calls = []
    if a.get('list') and a['list'] != lid:
        calls.append(('PUT', f"https://api.clickup.com/api/v3/workspaces/{workspace('move')}/tasks/{a['id']}/home_list/{a['list']}", None))
    if a.get('parent'):
        calls.append(('PUT', f"{API}/task/{a['id']}", {'parent': a['parent']}))
    import json
    for m, u, b in calls:
        if T.DRY:
            print(f"DRYRUN: {m} {u}{(' ' + json.dumps(b, separators=(',', ':'))) if b else ''}")
            continue
        rest(m, u, b, 'move')
    return f"moved {a['id']}" + (f" to list {a['list']}" if a.get('list') and a['list'] != lid else '') + (f" under {a['parent']}" if a.get('parent') else '')


def attach(a, v=''):
    out = _cli('attachment', 'add', a['id'], a['file'])
    note = T.tr_note(a)
    return [x for x in (out, note) if x is not None]


def image(a, v=''):
    """An inline description image (task-items Save-TrackerImages): the token only to ClickUp hosts."""
    if T.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    rx = r'(^|\.)clickup(-attachments)?\.com$'
    m = re.match(r'^https://([^/?#]+)', str(a.get('url') or ''), re.I)
    hd = {'Authorization': token()} if m and re.search(rx, m.group(1), re.I) else {}
    f = T.hook('tracker_image_file')
    if not f:
        raise NotImplementedError('tracker (clickup) image: tracker_image_file (task-items Get-TrackerImageFile) is not ported yet')
    r = f(a.get('url'), a.get('file'), hd, rx)
    if isinstance(r, dict) and r.get('why'):
        r['why'] = re.sub(r'pk_\w+', 'pk_***', str(r['why']))
    return r


def list_(a, v=''):
    """List ClickUp tasks in list a['list'] matching target status."""
    if not a.get('list'):
        raise RuntimeError('tracker list needs -List <id> (or tracker.list / trackerLists in kit.local.json)')
    out = []
    for pg in range(7):
        arr = [t for t in (T.tr_json(_cli('task', 'list', '--list-id', a['list'], '--status', a.get('status'), '--page', str(pg), '--json')) or []) if t and t.get('id')]
        out += [T.tr_row(str(t['id']), str(t.get('name') or ''), a.get('status'), [T.tr_who(u.get('id'), u.get('username')) for u in t.get('assignees') or []]) for t in arr]
        if len(arr) < 100:
            break
    else:
        T.cut(700, True)
    return out


def updated(a, v=''):
    """GET team/<id>/task: every task of a['lists'] changed since a['since'] (epoch s), subtasks and closed ones too -> [{id, name, status, list}]; a cut read raises."""
    u = f"{API}/team/{workspace('updated')}/task?subtasks=true&include_closed=true&order_by=updated&date_updated_gt={int(a['since'] * 1000)}"
    u, out = u + ''.join(f'&list_ids%5B%5D={x}' for x in a['lists']), []
    for pg in range(40):
        got = (rest('GET', f'{u}&page={pg}', None, 'updated') or {}).get('tasks')
        if got is None:
            break
        out += [{'id': str(t['id']), 'name': str(t.get('name') or ''), 'status': str((t.get('status') or {}).get('status') or ''), 'list': str((t.get('list') or {}).get('id') or '')} for t in got]
        if len(got) < 100:
            return out
    raise RuntimeError(f'tracker (clickup) updated: cut after {len(out)} tasks')


def owner(a, v=''):
    """No name: the login user of the CLI's own token (GET /user); all: its id, username and email."""
    from .. import net
    if a.get('name'):
        m = member_id(a['name'])
        if m is None and not T.DRY:   # dec-kit-ask-5: an unknown name errors, as every tracker
            raise RuntimeError(f"tracker (clickup): no workspace member named '{a['name']}'")
        return m
    if T.DRY:
        return None
    u = (net.http('GET', f'{API}/user', None, {'Authorization': token()}) or {}).get('user') or {}
    return [str(u.get('id') or ''), str(u.get('username') or ''), str(u.get('email') or '')] if a.get('all') else str(u.get('id') or '')


ITEM_MAX = 340   # ClickUp refuses longer checklist item names (HTTP 403 CHECK_054, 2026-12-21: 38 MR URLs); 345 seen accepted


def item_cap(t, n=ITEM_MAX):
    """'<id> · <words> · <URLs>' within n chars: trailing URLs give way to '+<k> MRs', then the words end in '…'."""
    t = str(t or '')
    if len(t) <= n:
        return t
    head, _, tail = t.rpartition(' · ') if re.match(r'https?://', t.rsplit(' · ', 1)[-1]) else (t, '', '')
    urls = tail.split()
    for k in range(len(urls), -1, -1):
        s = ' · '.join(x for x in (head, ' '.join(urls[:k] + ([f'+{len(urls) - k} MRs'] if k < len(urls) else []))) if x)
        if len(s) <= n:
            return s
    return s[:n - 1] + '…'


def checklist(a, v=''):
    """One checklist by name: items keyed by text up to the first ' · '; prune kit lines not wanted; keepDone keeps resolved."""
    def get():
        return next((c for c in (T.tr_json(_cli('task', 'view', a['id'], '--jq', '.checklists')) or []) if c and c.get('name') == a.get('name')), None)

    def key(t):
        return str(t or '').split(' · ', 1)[0].strip()
    cl = get()
    if not cl and not T.DRY:
        _cli('task', 'checklist', 'add', a['id'], a['name'])
        cl = get()
    if not cl:
        if T.DRY:
            return None
        raise RuntimeError(f"tracker (clickup): checklist '{a.get('name')}' not created on {a['id']}")
    items = [dict(w, text=item_cap(w.get('text'))) for w in a.get('items') or []]
    want = {key(w.get('text')): w for w in items}
    have, n, rm = {}, 0, 0
    for i in cl.get('items') or []:
        k = key(i.get('name'))
        unw = a.get('prune') and k not in want and not re.search(r'\s', k) and ' · ' in str(i.get('name') or '') and not (a.get('keepDone') and i.get('resolved'))
        gone = k in have or (k in want and i.get('resolved') and not want[k].get('done')) or unw
        if gone and (a.get('prune') or k not in have):
            _cli('task', 'checklist', 'item', 'remove', cl['id'], i['id'])
            n += 1
            rm += 1 if unw else 0
        elif k not in have:
            have[k] = i
    for w in items:
        i = have.get(key(w.get('text')))
        if not i:
            _cli('task', 'checklist', 'item', 'add', cl['id'], w['text'])
            n += 1
        elif i.get('name') != w.get('text'):
            _cli('task', 'checklist', 'item', 'edit', cl['id'], i['id'], '--name', w['text'])
            n += 1
    done = [w for w in items if w.get('done')]
    if done:
        have = {key(i.get('name')): i for i in ((get() or {}).get('items') or [])}
    for w in done:
        i = have.get(key(w.get('text')))
        if i and not i.get('resolved'):
            _cli('task', 'checklist', 'item', 'resolve', cl['id'], i['id'])
            n += 1
    return f"checklist {a.get('name')} on {a['id']}: {n} change(s), {rm} removed"


adapters.register('tracker', 'clickup', {
    'caps': {'checklist': True, 'subtasks': True, 'commentEdit': True, 'commentDelete': True, 'statuses': True, 'move': True, 'attach': True,
             'dependencies': True, 'labels': True, 'tagPrune': True, 'linkMarkers': True},
    'dependencies': dependencies, 'labels': labels, 'tag-prune': tag_prune,
    'url': lambda a, v='': f"https://app.clickup.com/t/{a['id']}",
    'view': view, 'status': status, 'statuses': statuses,
    'comment': lambda a, v='': comment(a['id'], '', a.get('text')),
    'comments': comments, 'files': files,
    'comment-edit': lambda a, v='': comment(a['id'], a.get('comment'), a.get('text')),
    'comment-delete': lambda a, v='': _cli('comment', 'delete', a['comment'], '--yes'),
    'create': create,
    'describe': lambda a, v='': describe(a['id'], str(a.get('text') or '')),
    'rename': lambda a, v='': _cli('task', 'edit', a['id'], '--name', a.get('name')),
    'assign': lambda a, v='': assign(a),
    'move': move, 'attach': attach, 'image': image, 'list': list_, 'updated': updated, 'owner': owner, 'checklist': checklist,
})
