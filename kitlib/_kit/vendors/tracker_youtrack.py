"""tracker-youtrack (_kit/vendors/tracker_youtrack.py): YouTrack REST /api (tracker.type youtrack; YOUTRACK_URL +
YOUTRACK_TOKEN); fields State / Assignee; changes by commands; list = project short name.
Sections: L17-51 rest · L54-266 tracker
Usage: imported by _kit.tracker.init when tracker.type is youtrack (registers itself). Exit codes: none (library)."""
import os, re, sys, time
from urllib.parse import quote

from .. import adapters
from .. import tracker as T
from ..config import setting
from . import tracker_rest as R

FIELDS = ('idReadable,summary,description,project(shortName),parent(issues(idReadable)),subtasks(issues(idReadable,summary,customFields(name,value(name)))),'
          'customFields(name,value(name,login)),tags(name)')


# ---- rest: calls, commands, fields, projects
def yt(method, path, body=None, file=''):
    """__TrYt: <YOUTRACK_URL>/api/<path> with the bearer token."""
    if not T.DRY and not (os.environ.get('YOUTRACK_URL') and os.environ.get('YOUTRACK_TOKEN')):
        raise RuntimeError('tracker (youtrack): set YOUTRACK_URL and YOUTRACK_TOKEN')
    from ..os_ import auth
    hd = dict(auth('YOUTRACK_TOKEN')) if os.environ.get('YOUTRACK_TOKEN') else {}
    hd['Accept'] = 'application/json'
    return R.http(method, f"{R.base('YOUTRACK_URL')}/api/{path}", body, hd, file)


def cmd(i, q):
    """__TrYtCmd: one command on one issue."""
    yt('POST', 'commands', {'query': q, 'issues': [{'idReadable': i}]})


def field(i, n):
    """__TrYtF: a custom field's value."""
    return next((f.get('value') for f in (i or {}).get('customFields') or [] if f.get('name') == n), None)


def project(short):
    """__TrYtProject: a project by short name; none outside a dry run raises."""
    p = next((x for x in yt('GET', 'admin/projects?fields=id,shortName&$top=500') or [] if isinstance(x, dict) and x.get('shortName') == short), None)
    if not p and not T.DRY:
        raise RuntimeError(f"tracker (youtrack): no project '{short}' (tracker.list = a project short name)")
    return p or {}


def _name(v):
    return str((v or {}).get('name') or '') if isinstance(v, dict) else ''


def _logins(v):
    return [x.get('login') for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict)]


# ---- tracker: the youtrack verbs
def view(a, v=''):
    """Fetch YouTrack issue details mapped to canonical task shape."""
    i = yt('GET', f"issues/{a['id']}?fields={FIELDS}") or {}
    if not isinstance(i, dict) or not i.get('idReadable'):
        return None
    subs = [{'id': s.get('idReadable'), 'name': s.get('summary'), 'status': _name(field(s, 'State')), 'url': T.url(s.get('idReadable'))}
            for s in (i.get('subtasks') or {}).get('issues') or [] if s]
    par = [x.get('idReadable') for x in (i.get('parent') or {}).get('issues') or []]
    return T.tr_tags({'id': i['idReadable'], 'name': i.get('summary'), 'status': _name(field(i, 'State')), 'url': T.url(i['idReadable']),
                      'parent': par[0] if par else None, 'assignees': [x for x in _logins(field(i, 'Assignee')) if x],
                      'list': str((i.get('project') or {}).get('shortName') or ''), 'description': str(i.get('description') or ''), 'subtasks': subs},
                     [t.get('name') for t in i.get('tags') or []])


def status(a, v=''):
    cmd(a['id'], f"State {{{a.get('status')}}}")
    return f"status of {a['id']}: {a.get('status')}"


def statuses(a, v=''):
    """The project's State values by ordinal; resolved -> closed, the first unresolved -> open, else custom."""
    p = project(a.get('scope'))
    cf = yt('GET', f"admin/projects/{p.get('id')}/customFields?fields=field(name),bundle(values(name,isResolved,ordinal))&$top=100") or []
    st = next((x for x in cf if (x.get('field') or {}).get('name') == 'State'), None) or {}
    vs = sorted([x for x in (st.get('bundle') or {}).get('values') or [] if x.get('name')], key=lambda x: int(x.get('ordinal') or 0))
    first = next((x['name'] for x in vs if not x.get('isResolved')), None)
    return [{'name': str(x['name']), 'type': 'closed' if x.get('isResolved') else 'open' if x['name'] == first else 'custom'} for x in vs]


def dependencies(a, v=''):
    """Waits on = the Depend link's 'depends on' side (by its verb per direction); missing ones added by command."""
    r = yt('GET', f"issues/{a['id']}?fields=links(direction,linkType(name,sourceToTarget,targetToSource),issues(idReadable))") or {}
    have = []
    for l in (r.get('links') or [] if isinstance(r, dict) else []):
        lt = l.get('linkType') or {}
        verb = lt.get('targetToSource') if str(l.get('direction') or '') == 'INWARD' else lt.get('sourceToTarget')
        if str(lt.get('name') or '') == 'Depend' and str(verb or '') == 'depends on':
            have += [str(x['idReadable']) for x in l.get('issues') or [] if x.get('idReadable')]
    for on in [x for x in a.get('on') or [] if x]:
        if on not in have:
            cmd(a['id'], f'depends on {on}')
            have.append(on)
    return have


def labels(a, v=''):
    """Tags by command (tag / untag {name}), only the ones that change."""
    r = yt('GET', f"issues/{a['id']}?fields=tags(name)") or {}
    tg = [t.get('name') for t in (r.get('tags') or [] if isinstance(r, dict) else [])]
    for l in [x for x in a.get('add') or [] if x and x not in tg]:
        cmd(a['id'], f'tag {{{l}}}')
    for l in [x for x in a.get('remove') or [] if x and x in tg]:
        cmd(a['id'], f'untag {{{l}}}')


def comment(a, v=''):
    yt('POST', f"issues/{a['id']}/comments?fields=id", {'text': a.get('text')})
    return f"commented on {a['id']}"


def comments(a, v=''):
    rows = []
    for _ in range(50):   # param-ok: page bound (50 x 100 comments); past it the newest are dropped
        pg = [c for c in yt('GET', f"issues/{a['id']}/comments?fields=id,text,created,author(login)&$skip={len(rows)}&$top=100") or [] if isinstance(c, dict)]
        rows += pg
        if len(pg) < 100:
            break
    return [T.tr_comment((c.get('author') or {}).get('login'), c.get('created'), c.get('text'), c.get('id')) for c in rows if c]


def comment_edit(a, v=''):
    yt('POST', f"issues/{a['id']}/comments/{a['comment']}?fields=id", {'text': a.get('text')})
    return f"edited comment {a['comment']}"


def comment_delete(a, v=''):
    yt('DELETE', f"issues/{a['id']}/comments/{a['comment']}")
    return f"deleted comment {a['comment']}"


def create(a, v=''):
    """Create a YouTrack issue (with optional parent subtask link and custom fields) and return readable ID/URL."""
    p = project(a.get('list'))
    t = yt('POST', 'issues?fields=idReadable', {'project': {'id': p.get('id')}, 'summary': a.get('name'), 'description': a.get('description')})
    i = t.get('idReadable') if isinstance(t, dict) and t.get('idReadable') else ('<new>' if T.DRY else None)
    if not i:
        return None
    c = ([f"subtask of {a['parent']}"] if a.get('parent') else []) + ([f"for {a['assignee']}"] if a.get('assignee') else []) + \
        ([f"Priority {R.prio_name(a['priority'], str(setting('tracker.priorities', 'Critical Major Normal Minor')))}"] if a.get('priority') else [])
    if c:
        try:
            cmd(i, ' '.join(c))
        except Exception as ex:   # the task is made: its id must reach the caller, a second try would make a second one
            print(f"WARNING: tracker (youtrack): {i} was created, but '{' '.join(c)}' was refused ({ex}): set it on {i}", file=sys.stderr)
    return {'id': i, 'url': T.url(i)}


def describe(a, v=''):
    yt('POST', f"issues/{a['id']}?fields=idReadable", {'description': a.get('text')})
    return f"described {a['id']}"


def rename(a, v=''):
    yt('POST', f"issues/{a['id']}?fields=idReadable", {'summary': a.get('name')})
    return f"renamed {a['id']}"


def move(a, v=''):
    """Project (list short name), then the subtask link (top: the old parent's link removed)."""
    if a.get('list'):
        p = next((x for x in yt('GET', 'admin/projects?fields=id,shortName&$top=500') or [] if isinstance(x, dict) and x.get('shortName') == a['list']), None)
        if not p and not T.DRY:
            raise RuntimeError(f"tracker (youtrack) move: no project '{a['list']}'")
        yt('POST', f"issues/{a['id']}?fields=idReadable", {'project': {'id': (p or {}).get('id')}})
    old = str((T.get_task(a['id']) or {}).get('parent') or '') if a.get('top') or a.get('parent') else ''
    if old and old != a.get('parent'):
        cmd(a['id'], f'remove subtask of {old}')
    if a.get('parent') and old != a['parent']:
        cmd(a['id'], f"subtask of {a['parent']}")
    return f"moved {a['id']}{' to ' + a['list'] if a.get('list') else ''}{': top-level' if a.get('top') else (' under ' + str(a['parent'])) if a.get('parent') else ''}"


def attach(a, v=''):
    yt('POST', f"issues/{a['id']}/attachments?fields=id", None, a['file'])
    note = T.tr_note(a)
    return [x for x in (f"attached {a.get('leaf')} to {a['id']}", note) if x is not None]


def files(a, v=''):
    """The issue's attachments (comment ones carry comment.id) -> [{name, url, comment}]."""
    rows = yt('GET', f"issues/{a['id']}/attachments?fields=name,url,comment(id)&$top=500") or []
    return [{'name': str(x.get('name') or ''), 'url': _abs(x['url']), 'comment': str((x.get('comment') or {}).get('id') or '')}
            for x in rows if isinstance(x, dict) and x.get('url')]


def _abs(u):
    """A file url is root-relative and holds any context path (/youtrack/api/files/...): the YOUTRACK_URL host joins it."""
    from urllib.parse import urlparse
    b = urlparse(R.base('YOUTRACK_URL'))
    return f'{b.scheme}://{b.netloc}{u}' if str(u).startswith('/') else str(u)


def assign(a, v=''):
    """tracker update -Assignee: the 'for <login>' command (as create); an unknown login fails the command."""
    cmd(a['id'], f"for {a['assignee']}")
    return f"assigned {a['id']}"


def list_(a, v=''):
    """Query YouTrack issues matching optional project and State name."""
    q = quote(f"{'project: {' + a['list'] + '} ' if a.get('list') else ''}State: {{{a.get('status')}}}", safe='')
    rows = yt('GET', f'issues?query={q}&fields=idReadable,summary,customFields(name,value(login,name))&$top=200') or []
    T.cut(200, len(rows) >= 200)
    out = []
    for x in rows:
        if isinstance(x, dict) and x.get('idReadable'):
            u = field(x, 'Assignee')
            out.append({'id': x['idReadable'], 'name': str(x.get('summary') or ''), 'status': a.get('status'),
                        'assignees': [T.tr_who(w.get('login'), w.get('name')) for w in (u if isinstance(u, list) else [u]) if isinstance(w, dict)]})
    return out


def tag_prune(a, v=''):
    """The tags the token sees, each counted live (issuesGetter/count; -1 = still counting, retried 5 x 1 s)."""
    al = [x for x in yt('GET', 'tags?fields=id,name&$top=500') or [] if isinstance(x, dict) and x.get('id')]

    def count(t):
        for _ in range(5):
            c = (yt('POST', 'issuesGetter/count?fields=count', {'query': f'tag: {{{t}}}'}) or {}).get('count')
            if c is None:
                return None
            if int(c) >= 0:
                return int(c)
            time.sleep(1)
        return None

    def delete(t):
        for ti in [x['id'] for x in al if str(x.get('name') or '').lower() == str(t).lower()]:
            yt('DELETE', f'tags/{ti}')
    return R.tag_prune_rows(R.base('YOUTRACK_URL'), list(dict.fromkeys(x.get('name') for x in al)), a.get('names') or [], count, delete)


def owner(a, v=''):
    """Look up the login whose full name is a['name'] (no name: the token user's login; an unknown name raises, dec-kit-ask-5); assigns nothing."""
    if not a.get('name'):
        return str((yt('GET', 'users/me?fields=login') or {}).get('login') or '')
    m = next((x for x in yt('GET', f"users?query={quote(a['name'], safe='')}&fields=login,fullName") or [] if isinstance(x, dict) and x.get('fullName') == a['name']), None)
    if not m and not T.DRY:
        raise RuntimeError(f"tracker (youtrack): no user named '{a['name']}'")
    return str((m or {}).get('login') or '')


def image(a, v=''):
    """An inline image (a /api/files/... path is on YOUTRACK_URL): the token only to that host, no redirect followed."""
    if T.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    from urllib.parse import urlparse
    from ..os_ import auth
    b = os.environ.get('YOUTRACK_URL', '')
    yh = '^' + re.escape(urlparse(b).netloc) + '$' if b.startswith('https://') else '^$'
    return R.image_file('youtrack', _abs(a.get('url') or ''), a.get('file'),
                        dict(auth('YOUTRACK_TOKEN')) if os.environ.get('YOUTRACK_TOKEN') else {}, yh)


adapters.register('tracker', 'youtrack', {
    'caps': {'linkMarkers': True},   # owner 2026-12-03: hidden HTML comments never proven live; the zero-width link is hidden in every renderer
    'url': lambda a, v='': f"{R.base('YOUTRACK_URL')}/issue/{a['id']}",
    'view': view, 'status': status, 'statuses': statuses, 'dependencies': dependencies, 'labels': labels, 'comment': comment, 'comments': comments,
    'comment-edit': comment_edit, 'comment-delete': comment_delete, 'create': create, 'describe': describe, 'rename': rename, 'move': move,
    'attach': attach, 'files': files, 'assign': assign, 'image': image, 'list': list_, 'tag-prune': tag_prune, 'owner': owner,
})
