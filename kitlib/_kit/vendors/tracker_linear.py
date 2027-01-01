"""tracker-linear (_kit/vendors/tracker_linear.py): Linear through GraphQL (tracker.type linear; LINEAR_API_KEY); ids =
identifiers (ENG-12), list = team key, status = workflow state name; texts are Markdown as is.
Sections: L13-64 graphql · L67-281 tracker
Usage: imported by _kit.tracker.init when tracker.type is linear (registers itself). Exit codes: none (library)."""
import os, re

from .. import adapters
from .. import tracker as T
from ..config import dig as _g, setting
from . import tracker_rest as R


# ---- graphql: calls, issue / label / user ids
def lin(q, v=None):
    """__TrLin: one GraphQL call -> data; errors raise."""
    if not T.DRY and not os.environ.get('LINEAR_API_KEY'):
        raise RuntimeError('tracker (linear): set LINEAR_API_KEY')
    r = R.http('POST', 'https://api.linear.app/graphql', {'query': q, 'variables': v or {}}, {'Authorization': os.environ.get('LINEAR_API_KEY', '')},
               **({'again': True} if q.lstrip().startswith('query') else {}))
    if isinstance(r, dict) and r.get('errors'):
        raise RuntimeError(f"tracker (linear): {r['errors'][0].get('message')}")
    return (r.get('data') if isinstance(r, dict) else None) or {}


def lin_set(i, inp):
    """__TrLinSet: issueUpdate."""
    lin('mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }', {'id': i, 'in': inp})


def lin_id(i):
    """__TrLinId: an identifier's uuid."""
    u = _g(lin('query($id: String!) { issue(id: $id) { id } }', {'id': i}), 'issue', 'id')
    if u:
        return u
    if T.DRY:
        return f'<uuid of {i}>'
    raise RuntimeError(f'tracker (linear): no issue {i}')


def lin_label(n, team, make=False):
    """__TrLinLabel: a workspace label or one of team's (workspace first is not wanted: a team label wins); make: created when missing."""
    nodes = _g(lin('query($n: String!) { issueLabels(filter: { name: { eqIgnoreCase: $n } }) { nodes { id team { key } } } }', {'n': n}), 'issueLabels', 'nodes') or []
    ok = [x for x in nodes if x.get('id') and (not x.get('team') or str(_g(x, 'team', 'key') or '') == team)]
    ok.sort(key=lambda x: bool(x.get('team')), reverse=True)
    if ok or not make:
        return ok[0]['id'] if ok else None
    l = _g(lin('mutation($n: String!) { issueLabelCreate(input: { name: $n }) { issueLabel { id } } }', {'n': n}), 'issueLabelCreate', 'issueLabel', 'id')
    if l:
        return l
    if T.DRY:
        return f'<label {n}>'
    raise RuntimeError(f"tracker (linear): label '{n}' not created")


def lin_user(n):
    """__TrLinUser: a user id by name, display name or email."""
    q = 'query($n: String!) { users(filter: { or: [{ name: { eqIgnoreCase: $n } }, { displayName: { eqIgnoreCase: $n } }, { email: { eqIgnoreCase: $n } }] }) { nodes { id } } }'
    ids = [x.get('id') for x in _g(lin(q, {'n': n}), 'users', 'nodes') or [] if x.get('id')]
    return ids[0] if ids else None


def _team_id(k):
    ids = [x.get('id') for x in _g(lin('query($k: String!) { teams(filter: { key: { eq: $k } }) { nodes { id } } }', {'k': k}), 'teams', 'nodes') or [] if x.get('id')]
    return ids[0] if ids else None


# ---- tracker: the linear verbs
def view(a, v=''):
    """Fetch Linear issue details via GraphQL mapped to canonical task shape."""
    q = ('query($id: String!) { issue(id: $id) { identifier title url description state { name } assignee { name } parent { identifier } team { key } '
         'labels { nodes { name } } children { nodes { identifier title url state { name } } } } }')
    i = lin(q, {'id': a['id']}).get('issue')
    if not i:
        return None
    subs = [{'id': c.get('identifier'), 'name': c.get('title'), 'status': str(_g(c, 'state', 'name') or ''), 'url': c.get('url')} for c in _g(i, 'children', 'nodes') or [] if c]
    who = _g(i, 'assignee', 'name')
    return T.tr_tags({'id': i.get('identifier'), 'name': i.get('title'), 'status': str(_g(i, 'state', 'name') or ''), 'url': i.get('url'),
                      'parent': _g(i, 'parent', 'identifier'), 'assignees': [who] if who else [], 'list': _g(i, 'team', 'key'), 'subtasks': subs,
                      'description': str(i.get('description') or '')}, [x.get('name') for x in _g(i, 'labels', 'nodes') or []])


def dependencies(a, v=''):
    """Waits on = a 'blocks' relation from the blocker (inverseRelations); missing ones added; returns what it waits on now."""
    q = 'query($id: String!) { issue(id: $id) { inverseRelations(first: 100) { nodes { type issue { identifier } } } } }'
    have = [str(_g(x, 'issue', 'identifier')) for x in _g(lin(q, {'id': a['id']}), 'issue', 'inverseRelations', 'nodes') or [] if str(x.get('type') or '') == 'blocks' and _g(x, 'issue', 'identifier')]
    for on in [x for x in a.get('on') or [] if x]:
        if on not in have:
            lin('mutation($in: IssueRelationCreateInput!) { issueRelationCreate(input: $in) { success } }',
                {'in': {'issueId': lin_id(on), 'relatedIssueId': lin_id(a['id']), 'type': 'blocks'}})
            have.append(on)
    return have


def labels(a, v=''):
    """By name, only the ones that change: add = a workspace or team label (made when missing); remove = the issue's own."""
    i = lin('query($id: String!) { issue(id: $id) { id team { key } labels { nodes { id name } } } }', {'id': a['id']}).get('issue') or {}
    iid = i.get('id') or f"<uuid of {a['id']}>"
    on = [x for x in _g(i, 'labels', 'nodes') or [] if x]

    def has(n):
        return [x for x in on if str(x.get('name') or '').lower() == str(n).lower()]
    for l in [x for x in a.get('add') or [] if x and not has(x)]:
        lin('mutation($id: String!, $l: String!) { issueAddLabel(id: $id, labelId: $l) { success } }', {'id': iid, 'l': lin_label(l, str(_g(i, 'team', 'key') or ''), True)})
    for l in [x for x in a.get('remove') or [] if x]:
        for x in has(l):
            lin('mutation($id: String!, $l: String!) { issueRemoveLabel(id: $id, labelId: $l) { success } }', {'id': iid, 'l': x.get('id')})


def status(a, v=''):
    """Update Linear issue workflow state by matching candidate status names."""
    nodes = _g(lin('query($id: String!) { issue(id: $id) { team { states { nodes { id name } } } } }', {'id': a['id']}), 'issue', 'team', 'states', 'nodes') or []
    s = next((x for x in nodes if str(x.get('name') or '').lower() == str(a.get('status') or '').lower()), None)
    if not s and not T.DRY:
        raise RuntimeError(f"tracker (linear): no workflow state '{a.get('status')}' in the team of {a['id']}")
    lin_set(a['id'], {'stateId': s.get('id') if s else None})
    return f"status of {a['id']}: {a.get('status')}"


def statuses(a, v=''):
    """A team's workflow states (scope = team key) by position; backlog / unstarted -> open, completed / canceled -> closed, else custom."""
    teams = _g(lin('query($k: String!) { teams(filter: { key: { eq: $k } }) { nodes { states { nodes { name type position } } } } }', {'k': a.get('scope')}), 'teams', 'nodes') or []
    sts = sorted([s for s in (_g(teams[0], 'states', 'nodes') if teams else []) or [] if s.get('name')], key=lambda s: float(s.get('position') or 0))
    return [{'name': s['name'], 'type': {'backlog': 'open', 'unstarted': 'open', 'completed': 'closed', 'canceled': 'closed'}.get(str(s.get('type') or ''), 'custom')} for s in sts]


def comment(a, v=''):
    lin('mutation($id: String!, $b: String!) { commentCreate(input: { issueId: $id, body: $b }) { success } }', {'id': a['id'], 'b': a.get('text')})
    return f"commented on {a['id']}"


def comments(a, v=''):
    q = ('query($id: String!, $after: String) { issue(id: $id) { comments(first: 100, after: $after) { nodes { id body createdAt user { name } } '
         'pageInfo { hasNextPage endCursor } } } }')
    cs, cur = [], None
    for _ in range(50):   # param-ok: page bound (50 x 100 comments); past it the newest are dropped
        r = _g(lin(q, {'id': a['id'], 'after': cur}), 'issue', 'comments') or {}
        cs += [c for c in r.get('nodes') or [] if c]
        cur = _g(r, 'pageInfo', 'endCursor')
        if not (_g(r, 'pageInfo', 'hasNextPage') and cur):
            break
    return [T.tr_comment(_g(c, 'user', 'name'), c.get('createdAt'), c.get('body'), c.get('id')) for c in cs]


def comment_edit(a, v=''):
    lin('mutation($id: String!, $b: String!) { commentUpdate(id: $id, input: { body: $b }) { success } }', {'id': a['comment'], 'b': a.get('text')})
    return f"edited comment {a['comment']}"


def comment_delete(a, v=''):
    lin('mutation($id: String!) { commentDelete(id: $id) { success } }', {'id': a['comment']})
    return f"deleted comment {a['comment']}"


def create(a, v=''):
    """Create a new Linear issue (with optional parent/priority/assignee) and return identifier/URL."""
    inp = {'teamId': _team_id(a.get('list')), 'title': a.get('name'), 'description': a.get('description')}
    if a.get('parent'):
        inp['parentId'] = lin_id(a['parent'])   # an unknown parent raises, never a silent top-level issue
    if a.get('assignee'):
        inp['assigneeId'] = a['assignee'] if re.fullmatch(r'[0-9a-f-]{36}', str(a['assignee'])) else lin_user(a['assignee'])
        if not inp['assigneeId'] and not T.DRY:
            raise RuntimeError(f"tracker (linear) create: no user '{a['assignee']}', nothing created")
    if re.fullmatch(r'[1-4]', str(a.get('priority') or '')):
        inp['priority'] = int(a['priority'])   # Linear 1 urgent .. 4 low, as the kit
    i = _g(lin('mutation($in: IssueCreateInput!) { issueCreate(input: $in) { issue { identifier url } } }', {'in': inp}), 'issueCreate', 'issue')
    if i:
        return {'id': i.get('identifier'), 'url': i.get('url')}
    if T.DRY:
        return {'id': '<new>', 'url': ''}


def describe(a, v=''):
    lin_set(a['id'], {'description': a.get('text')})
    return f"described {a['id']}"


def rename(a, v=''):
    lin_set(a['id'], {'title': a.get('name')})
    return f"renamed {a['id']}"


def files(a, v=''):
    """One query: upload attachments, then uploads.linear.app links in the description and first 100 comments (an upload is a link, an
    attachment only when attachmentCreate made one; other attachments are PR / Slack links, no files) -> [{name, url, comment}]."""
    q = ('query($id: String!) { issue(id: $id) { description attachments(first: 100) { nodes { title url } } '
         'comments(first: 100) { nodes { id body } } } }')
    i = lin(q, {'id': a['id']}).get('issue') or {}
    up = r'^https://uploads\.linear\.app/'
    rows = [{'name': str(x.get('title') or ''), 'url': str(x['url']), 'comment': ''} for x in _g(i, 'attachments', 'nodes') or [] if re.match(up, str(x.get('url') or ''))]
    for cid, t in [('', i.get('description'))] + [(str(c.get('id') or ''), c.get('body')) for c in _g(i, 'comments', 'nodes') or [] if c]:
        rows += [{'name': m[1], 'url': m[2], 'comment': cid} for m in re.finditer(r'\[([^\]]*)\]\((https://uploads\.linear\.app/[^)\s]+)\)', str(t or ''))]
    return list({r['url']: r for r in rows}.values())


def assign(a, v=''):
    """tracker update -Assignee: assigneeId (a uuid, else by name / display name / email); an unknown name raises."""
    w = str(a['assignee'])
    u = w if re.fullmatch(r'[0-9a-f-]{36}', w) else lin_user(w)
    if not u and not T.DRY:
        raise RuntimeError(f"tracker (linear) assign: no user '{w}'")
    lin_set(a['id'], {'assigneeId': u})
    return f"assigned {a['id']}"


def move(a, v=''):
    """parentId (top: null), teamId from the team key (list)."""
    inp = {}
    if a.get('list'):
        tid = _team_id(a['list'])
        if not tid and not T.DRY:
            raise RuntimeError(f"tracker (linear) move: no team '{a['list']}'")
        inp['teamId'] = tid
    if a.get('top'):
        inp['parentId'] = None
    elif a.get('parent'):
        inp['parentId'] = lin_id(a['parent'])
    lin_set(a['id'], inp)
    return f"moved {a['id']}{' to team ' + a['list'] if a.get('list') else ''}{': top-level' if a.get('top') else (' under ' + str(a['parent'])) if a.get('parent') else ''}"


def list_(a, v=''):
    """List Linear issues filtered by state name (and optional team)."""
    f = {'state': {'name': {'eqIgnoreCase': a.get('status')}}}
    if a.get('list'):
        f['team'] = {'key': {'eq': a['list']}}
    nodes = _g(lin('query($f: IssueFilter) { issues(filter: $f, first: 200) { nodes { identifier title assignee { id name } } } }', {'f': f}), 'issues', 'nodes') or []
    T.cut(200, len(nodes) >= 200)
    return [{'id': x.get('identifier'), 'name': str(x.get('title') or ''), 'status': a.get('status'),
             'assignees': [T.tr_who(x['assignee'].get('id'), x['assignee'].get('name'))] if x.get('assignee') else []} for x in nodes if x]


def tag_prune(a, v=''):
    """Workspace + team labels (group labels kept), each id counted live by its issues (archived too)."""
    al = [x for x in _g(lin('query { issueLabels(first: 250) { nodes { id name isGroup } } }'), 'issueLabels', 'nodes') or [] if x.get('id') and not x.get('isGroup')]

    def ids(t):
        return [x['id'] for x in al if str(x.get('name') or '').lower() == str(t).lower()]

    def count(t):
        n = 0
        for li in ids(t):
            il = lin('query($id: String!) { issueLabel(id: $id) { issues(first: 1, includeArchived: true) { nodes { id } } } }', {'id': li}).get('issueLabel')
            if not il:
                return None
            n += len([x for x in _g(il, 'issues', 'nodes') or [] if x])
        return n

    def delete(t):
        for li in ids(t):
            if not _g(lin('mutation($id: String!) { issueLabelDelete(id: $id) { success } }', {'id': li}), 'issueLabelDelete', 'success'):
                raise RuntimeError(f'issueLabelDelete {t} refused')
    return R.tag_prune_rows(setting('tracker.org', 'linear'), list(dict.fromkeys(x.get('name') for x in al)), a.get('names') or [], count, delete)


def owner(a, v=''):
    """Look up the user id for a['name'] (name, display name or email; no name: the token user's id; an unknown name raises, dec-kit-ask-5)."""
    if a.get('name'):
        u = lin_user(a['name'])
        if not u and not T.DRY:
            raise RuntimeError(f"tracker (linear): no user named '{a['name']}'")
        return u or ''
    me = lin('query { viewer { id name } }').get('viewer') or {}
    return [me.get('id'), me.get('name')] if a.get('all') else me.get('id')


def image(a, v=''):
    """An inline image: Linear's uploads need the API key, sent only to its upload host, no redirect followed."""
    if T.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    k = os.environ.get('LINEAR_API_KEY', '')
    return R.image_file('linear', a.get('url'), a.get('file'), {'Authorization': k} if k else {}, r'^uploads\.linear\.app$')


adapters.register('tracker', 'linear', {
    'caps': {'linkMarkers': True},   # owner 2026-12-03: hidden HTML comments never proven live; the zero-width link is hidden in every renderer
    'url': lambda a, v='': f"https://linear.app/{setting('tracker.org', '<tracker.org>')}/issue/{a['id']}",
    'view': view, 'dependencies': dependencies, 'labels': labels, 'status': status, 'statuses': statuses, 'comment': comment, 'comments': comments,
    'comment-edit': comment_edit, 'comment-delete': comment_delete, 'create': create, 'describe': describe, 'rename': rename, 'assign': assign, 'move': move,
    'files': files, 'image': image, 'list': list_, 'tag-prune': tag_prune, 'owner': owner,
})
