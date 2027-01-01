"""tracker-jira (_kit/vendors/tracker_jira.py): Jira Cloud (tracker.type jira: REST v3, ADF texts, JIRA_BASE_URL + JIRA_EMAIL +
JIRA_API_TOKEN) and Jira Server / Data Center (jira-server: REST v2, wiki texts, JIRA_TOKEN bearer or email + token).
Sections: L14-115 texts · L118-138 rest · L141-339 tracker
Usage: imported by _kit.tracker.init when tracker.type is jira | jira-server (registers both). Exit codes: none (library)."""
import base64, os, re
from urllib.parse import quote, urlparse

from .. import adapters
from .. import tracker as T
from ..config import setting
from . import tracker_rest as R


# ---- texts: Markdown <-> ADF (cloud) and wiki (server)
def adf_para(s):
    """__TrAdfPara: one paragraph of inline runs (hardBreak, strong / code / link marks)."""
    from ..markdown import md_inline
    runs = []
    for r in md_inline(s):
        m = r.get('mark')
        if m == 'br':
            runs.append({'type': 'hardBreak'})
        elif m == 'bold':
            runs.append({'type': 'text', 'text': r['text'], 'marks': [{'type': 'strong'}]})
        elif m == 'code':
            runs.append({'type': 'text', 'text': r['text'], 'marks': [{'type': 'code'}]})
        elif m == 'link':
            runs.append({'type': 'text', 'text': r['text'], 'marks': [{'type': 'link', 'attrs': {'href': r.get('url')}}]})
        elif r.get('text'):
            runs.append({'type': 'text', 'text': r['text']})
    return {'type': 'paragraph', 'content': runs}


def adf(text):
    """__TrAdf: Markdown -> an ADF doc (tables, bullet lists, paragraphs)."""
    from ..markdown import from_markdown
    out = []
    for b in from_markdown(text):
        if b['type'] == 'table':
            out.append({'type': 'table', 'content': [{'type': 'tableRow', 'content': [{'type': 'tableCell' if ri else 'tableHeader', 'content': [adf_para(c)]}
                                                                                       for c in row]} for ri, row in enumerate(b['rows'])]})
        elif b['type'] == 'item':
            li = {'type': 'listItem', 'content': [adf_para(b['text'])]}
            if out and out[-1]['type'] == 'bulletList':
                out[-1]['content'].append(li)
            else:
                out.append({'type': 'bulletList', 'content': [li]})
        else:
            out.append(adf_para(b['text']))
    return {'type': 'doc', 'version': 1, 'content': out or [{'type': 'paragraph', 'content': []}]}


def adf_text(n):
    """__TrAdfText: ADF -> the Markdown it came from (tables, lists, marks)."""
    if n is None:
        return ''
    if isinstance(n, str):
        return n
    t = n.get('type')
    if t == 'text':
        s = str(n.get('text') or '')
        for mk in n.get('marks') or []:
            if mk.get('type') == 'strong':
                s = f'**{s}**'
            elif mk.get('type') == 'code':
                s = f'`{s}`'
            elif mk.get('type') == 'link':
                s = f"[{s}]({(mk.get('attrs') or {}).get('href')})"
        return s
    if t == 'hardBreak':
        return '\n'
    if t == 'table':
        rows = n.get('content') or []
        tr = ['| ' + ' | '.join(re.sub(r'\n+', '<br>', '\n'.join(adf_text(x) for x in c.get('content') or []).strip().replace('|', '\\|'))
                                for c in r.get('content') or []) + ' |' for r in rows]
        if not tr:
            return ''
        return '\n'.join([tr[0], '|' + '---|' * len(rows[0].get('content') or [])] + tr[1:]) + '\n'
    inner = ''.join(adf_text(x) for x in n.get('content') or [])
    if t == 'listItem':
        return f'- {inner.strip()}\n'
    return inner + '\n' if t in ('paragraph', 'heading', 'codeBlock') else inner


def wiki_runs(s):
    """__TrWikiRuns: inline runs in Jira wiki: *bold*, {{code}}, [text|url], \\\\ breaks."""
    from ..markdown import md_inline
    out = []
    for r in md_inline(s):
        m = r.get('mark')
        out.append(' \\\\ ' if m == 'br' else f"*{r['text']}*" if m == 'bold' else '{{' + r['text'] + '}}' if m == 'code'
                   else f"[{re.sub(r'[][|]', ' ', r['text'])}|{r.get('url')}]" if m == 'link' else r['text'])
    return ''.join(out)


def wiki(text):
    """__TrWiki: Markdown -> Jira wiki (server): ||head|| / |cell| tables, * items; a stray | in a cell -> /."""
    from ..markdown import from_markdown
    lines = []
    for b in from_markdown(text):
        if b['type'] == 'table':
            for ri, row in enumerate(b['rows']):
                sep = '|' if ri else '||'
                cells = [re.sub(r'\|(?![^\[]*\])', '/', wiki_runs(c)) for c in row]
                lines.append(sep + sep.join(c if c.strip() else ' ' for c in cells) + sep)
        elif b['type'] == 'item':
            lines.append(f"* {wiki_runs(b['text'])}")
        else:
            lines.append(wiki_runs(b['text']))
    return '\n'.join(lines)


def jdoc(t):
    """__TrJDoc: cloud -> ADF, server -> wiki (Markdown marks would show as typed)."""
    return adf(t) if T.TYPE == 'jira' else wiki(t)


# ---- rest: auth and calls
def auth():
    """__TrJiraAuth: server + JIRA_TOKEN -> bearer; JIRA_EMAIL + JIRA_API_TOKEN -> basic; else {}."""
    if T.TYPE != 'jira' and os.environ.get('JIRA_TOKEN'):
        from ..os_ import auth as kit_auth
        return dict(kit_auth('JIRA_TOKEN'))
    if os.environ.get('JIRA_EMAIL') and os.environ.get('JIRA_API_TOKEN'):
        b = base64.b64encode(f"{os.environ['JIRA_EMAIL']}:{os.environ['JIRA_API_TOKEN']}".encode('utf-8')).decode('ascii')
        return {'Authorization': 'Basic ' + b}
    return {}


def jira(method, path, body=None, file=''):
    """__TrJira: REST v3 (cloud) / v2 (server) under JIRA_BASE_URL; credentials missing outside a dry run raise."""
    h = auth()
    if not T.DRY and not (os.environ.get('JIRA_BASE_URL') and h.get('Authorization')):
        raise RuntimeError(f"tracker ({T.TYPE}): set JIRA_BASE_URL and JIRA_EMAIL + JIRA_API_TOKEN{' (or JIRA_TOKEN)' if T.TYPE != 'jira' else ''}")
    h['Accept'] = 'application/json'
    if file:
        h['X-Atlassian-Token'] = 'no-check'
    return R.http(method, f"{R.base('JIRA_BASE_URL')}/rest/api/{3 if T.TYPE == 'jira' else 2}/{path}", body, h, file)


# ---- tracker: the jira / jira-server verbs
def view(a, v=''):
    """Fetch Jira issue details mapped to canonical task shape."""
    j = jira('GET', f"issue/{a['id']}?fields=summary,status,parent,assignee,subtasks,project,description,labels") or {}
    if not isinstance(j, dict) or not j.get('key'):
        return None
    f = j.get('fields') or {}
    subs = [T.tr_sub(s['key'], (s.get('fields') or {}).get('summary'), str(((s.get('fields') or {}).get('status') or {}).get('name') or ''), T.url(s['key']))
            for s in f.get('subtasks') or [] if s]
    who = [x.get('displayName') for x in [f.get('assignee')] if x]
    return T.tr_tags(T.tr_task(j['key'], f.get('summary'), str((f.get('status') or {}).get('name') or ''), T.url(j['key']), (f.get('parent') or {}).get('key'),
                               who, str((f.get('project') or {}).get('key') or ''), subs, adf_text(f.get('description')).strip()), f.get('labels') or [])


def status(a, v=''):
    """Transition Jira issue a['id'] to target status name via matching workflow transition."""
    i, name = a['id'], str(a.get('status') or '')
    t = jira('GET', f'issue/{i}/transitions') or {}
    trs = t.get('transitions') or [] if isinstance(t, dict) else []
    tr = next((x for x in trs if str(x.get('name') or '').lower() == name.lower() or str((x.get('to') or {}).get('name') or '').lower() == name.lower()), None)
    if not tr and not T.DRY:
        raise RuntimeError(f"tracker ({T.TYPE}): no transition to '{name}' from the current status of {i} (have: {', '.join(str((x.get('to') or {}).get('name')) for x in trs)})")
    jira('POST', f'issue/{i}/transitions', {'transition': {'id': tr['id'] if tr else f"<id of '{name}'>"}})
    return f'status of {i}: {name}'


def statuses(a, v=''):
    """A project's workflow statuses (all issue types); type = status category: new -> open, done -> closed, else custom."""
    seen, out = set(), []
    for it in jira('GET', f"project/{a.get('scope')}/statuses") or []:
        for s in it.get('statuses') or []:
            if s.get('name') and s['name'] not in seen:
                seen.add(s['name'])
                out.append({'name': s['name'], 'type': {'new': 'open', 'done': 'closed'}.get(str((s.get('statusCategory') or {}).get('key') or ''), 'custom')})
    return out


def comment(a, v=''):
    if jira('POST', f"issue/{a['id']}/comment", {'body': jdoc(a.get('text'))}):
        return f"commented on {a['id']}"


def comments(a, v=''):
    cs = []
    for _ in range(50):   # param-ok: page bound (50 x 100 comments); past it the newest are dropped
        r = jira('GET', f"issue/{a['id']}/comment?startAt={len(cs)}&maxResults=100") or {}
        pg = [c for c in (r.get('comments') or [] if isinstance(r, dict) else []) if c]
        cs += pg
        if not pg or len(cs) >= int(r.get('total') or 0):
            break
    return [T.tr_comment((c.get('author') or {}).get('displayName'), c.get('created'), adf_text(c.get('body')).strip(), c.get('id')) for c in cs]


def comment_edit(a, v=''):
    jira('PUT', f"issue/{a['id']}/comment/{a['comment']}", {'body': jdoc(a.get('text'))})
    return f"edited comment {a['comment']}"


def comment_delete(a, v=''):
    jira('DELETE', f"issue/{a['id']}/comment/{a['comment']}")
    return f"deleted comment {a['comment']}"


def create(a, v=''):
    """Create a Jira issue or subtask in project a['list'] and return created key/URL."""
    f = {'project': {'key': a.get('list')}, 'summary': a.get('name'), 'description': jdoc(a.get('description')),
         'issuetype': {'name': setting('tracker.subtaskType', 'Subtask') if a.get('parent') else setting('tracker.issueType', 'Task')}}
    if a.get('parent'):
        f['parent'] = {'key': a['parent']}
    if a.get('assignee'):
        f['assignee'] = {'accountId': a['assignee']} if T.TYPE == 'jira' else {'name': a['assignee']}
    if a.get('priority'):
        f['priority'] = {'name': R.prio_name(a['priority'], str(setting('tracker.priorities', 'Highest High Medium Low')))}
    t = jira('POST', 'issue', {'fields': f})
    if isinstance(t, dict) and t.get('key'):
        return {'id': t['key'], 'url': T.url(t['key'])}
    if T.DRY:
        return {'id': '<new>', 'url': ''}


def describe(a, v=''):
    jira('PUT', f"issue/{a['id']}", {'fields': {'description': jdoc(a.get('text'))}})
    return f"described {a['id']}"


def rename(a, v=''):
    jira('PUT', f"issue/{a['id']}", {'fields': {'summary': a.get('name')}})
    return f"renamed {a['id']}"


def assign(a, v=''):
    who = str(a['assignee'])
    if T.TYPE == 'jira' and not re.match(r'^[0-9a-f:-]{20,}$', who):   # Cloud wants an accountId: look the name or email up
        found = jira('GET', f"user/search?query={quote(who, safe='')}") or []   # a search: 'Mar' finds Maria
        u = next((x for x in found if who.lower() in (str(x.get('displayName') or '').lower(), str(x.get('emailAddress') or '').lower())), None)
        if not u and '@' in who and len(found) == 1:   # Cloud leaves a hidden e-mail out of the answer
            u = found[0]
        who = str((u or {}).get('accountId') or '')
        if not who:
            raise RuntimeError(f"tracker (jira) assign: no user '{a['assignee']}'")
    jira('PUT', f"issue/{a['id']}/assignee", {'accountId': who} if T.TYPE == 'jira' else {'name': who})
    return f"assigned {a['id']}"


def move(a, v=''):
    """Parent field (top: cleared, team-managed projects); another project needs Jira's bulk move: refused."""
    if a.get('list'):
        raise RuntimeError(f"tracker (jira) move: another project ({a['list']}) needs Jira's bulk move (UI or bulk API); -Parent / -NoParent only")
    jira('PUT', f"issue/{a['id']}", {'fields': {'parent': None if a.get('top') else {'key': a.get('parent')}}})
    return f"moved {a['id']}: {'top-level' if a.get('top') else 'under ' + str(a.get('parent'))}"


def attach(a, v=''):
    jira('POST', f"issue/{a['id']}/attachments", None, a['file'])
    note = T.tr_note(a)
    return [x for x in (f"attached {a.get('leaf')} to {a['id']}", note) if x is not None]


def images(a, v=''):
    """ADF / wiki keep an inline image as a media node, no URL: the issue's image attachments."""
    r = jira('GET', f"issue/{a['id']}?fields=attachment") or {}
    return [str(x['content']) for x in ((r.get('fields') or {}).get('attachment') or [] if isinstance(r, dict) else []) if str(x.get('mimeType') or '').startswith('image/') and x.get('content')]


def files(a, v=''):
    """A comment's file is an issue attachment (no comment link in the API): every attachment -> [{name, url, comment}]."""
    r = jira('GET', f"issue/{a['id']}?fields=attachment") or {}
    return [{'name': str(x.get('filename') or ''), 'url': str(x['content']), 'comment': ''} for x in ((r.get('fields') or {}).get('attachment') or [] if isinstance(r, dict) else []) if isinstance(x, dict) and x.get('content')]


def image(a, v=''):
    """One image: the account's auth only to the JIRA_BASE_URL host; Cloud's redirect to its media host followed without it."""
    if T.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    b = os.environ.get('JIRA_BASE_URL', '')
    jh = '^' + re.escape(urlparse(b).netloc) + '$' if b.startswith('https://') else '^$'
    return R.image_file('jira', a.get('url'), a.get('file'), auth(), jh, r'(^|\.)atlassian\.com$')


def list_(a, v=''):
    """Search Jira issues matching project and status via JQL."""
    q = quote(f"project = \"{a.get('list')}\" AND status = \"{a.get('status')}\"", safe='')
    j = jira('GET', f"{'search/jql' if T.TYPE == 'jira' else 'search'}?jql={q}&fields=summary,assignee&maxResults=200") or {}
    out = []
    T.cut(len(j.get('issues') or []), bool(j.get('nextPageToken')) or int(j.get('total') or 0) > len(j.get('issues') or [])) if isinstance(j, dict) else None
    for x in (j.get('issues') or [] if isinstance(j, dict) else []):
        if x and x.get('key'):
            u = (x.get('fields') or {}).get('assignee')
            out.append(T.tr_row(x['key'], str((x.get('fields') or {}).get('summary') or ''), a.get('status'),
                                [T.tr_who(u.get('accountId') or u.get('name'), u.get('displayName'))] if u else []))
    return out


def dependencies(a, v=''):
    """Waits on = a Blocks link (tracker.blockLinkType) whose inwardIssue is the blocker; written with the blocker as inwardIssue."""
    lt = str(setting('tracker.blockLinkType', 'Blocks'))
    r = jira('GET', f"issue/{a['id']}?fields=issuelinks") or {}
    have = [str(l['inwardIssue']['key']) for l in ((r.get('fields') or {}).get('issuelinks') or [] if isinstance(r, dict) else [])
            if str((l.get('type') or {}).get('name') or '') == lt and (l.get('inwardIssue') or {}).get('key')]
    for on in [x for x in a.get('on') or [] if x]:
        if on not in have:
            jira('POST', 'issueLink', {'type': {'name': lt}, 'inwardIssue': {'key': on}, 'outwardIssue': {'key': a['id']}})
            have.append(on)
    return have


def _label(s):
    return re.sub(r'[^a-z0-9]+', '-', str(s).lower()).strip('-')


def labels(a, v=''):
    """Labels hold no spaces (kebab); add + remove in one update."""
    ops = [{'add': _label(x)} for x in a.get('add') or [] if x] + [{'remove': _label(x)} for x in a.get('remove') or [] if x]
    jira('PUT', f"issue/{a['id']}", {'update': {'labels': ops}})


def owner(a, v=''):
    """No name: the login user (cloud accountId, server name; all: + displayName); a name: that user's; an unknown name raises (dec-kit-ask-5)."""
    k = 'accountId' if T.TYPE == 'jira' else 'name'
    if not a.get('name'):
        me = jira('GET', 'myself') or {}
        return [str(me.get(k) or ''), str(me.get('displayName') or '')] if a.get('all') else str(me.get(k) or '')
    rows = jira('GET', f"user/search?{'query' if T.TYPE == 'jira' else 'username'}={quote(a['name'], safe='')}") or []
    m = next((x for x in rows if isinstance(x, dict) and x.get('displayName') == a['name']), None)
    if not m and not T.DRY:   # owner 2026-12-22 (dec-kit-ask-5): a typo'd name never assigns the token user
        raise RuntimeError(f"tracker ({T.TYPE}): no user named '{a['name']}'")
    return str((m or {}).get(k) or '')


VERBS = {
    'caps': {'linkMarkers': True},   # ADF and wiki have no hidden node: markers go as zero-width links
    'url': lambda a, v='': f"{R.base('JIRA_BASE_URL')}/browse/{a['id']}",
    'view': view, 'status': status, 'statuses': statuses, 'comment': comment, 'comments': comments, 'comment-edit': comment_edit,
    'comment-delete': comment_delete, 'create': create, 'describe': describe, 'rename': rename, 'assign': assign, 'move': move, 'attach': attach,
    'images': images, 'files': files, 'image': image, 'list': list_, 'dependencies': dependencies, 'labels': labels, 'owner': owner,
}
adapters.register('tracker', 'jira', VERBS)
adapters.register('tracker', 'jira-server', dict(VERBS, caps={'linkMarkers': True, 'image': True, 'images': True}))   # REST v2; caps add image / images (labels are native tags)
