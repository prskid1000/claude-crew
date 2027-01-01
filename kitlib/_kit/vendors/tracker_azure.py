"""tracker-azure (_kit/vendors/tracker_azure.py): Azure Boards work items (tracker.type azure; REST 7.1; tracker.org +
tracker.project, AZURE_DEVOPS_EXT_PAT); list = area path; texts are HTML (Markdown converted both ways).
Sections: L15-43 rest · L46-107 html · L110-357 tracker
Usage: imported by _kit.tracker.init when tracker.type is azure (registers itself). Exit codes: none (library)."""
import html as H
import os, re
from urllib.parse import quote

from .. import adapters
from .. import tracker as T
from ..config import setting
from . import tracker_rest as R


# ---- rest: Azure DevOps REST calls
def az(method, path, body=None, ctype='', file=''):
    """__TrAz: <org>/<project>/_apis/<path> (a leading / skips the project); api-version 7.1 (comments -preview.4, tags -preview.1)."""
    if not T.DRY and not os.environ.get('AZURE_DEVOPS_EXT_PAT'):
        raise RuntimeError('tracker (azure): set AZURE_DEVOPS_EXT_PAT')
    pj = '' if path.startswith('/') else quote(str(setting('tracker.project', '<tracker.project>')), safe='') + '/'
    u = f"https://dev.azure.com/{setting('tracker.org', '<tracker.org>')}/{pj}_apis/{path.lstrip('/')}"
    ver = '-preview.4' if '/comments' in path else ('-preview.1' if path.startswith('wit/tags') else '')
    from ..os_ import auth
    hd = dict(auth('AZURE_DEVOPS_EXT_PAT', 'basic')) if os.environ.get('AZURE_DEVOPS_EXT_PAT') else {}
    return R.http(method, f"{u}{'&' if '?' in u else '?'}api-version=7.1{ver}", body, hd, file, ctype)


def az_set(i, f):
    """__TrAzSet: fields by JSON patch."""
    return az('PATCH', f'wit/workitems/{i}', [{'op': 'add', 'path': f'/fields/{k}', 'value': v} for k, v in f.items()], 'application/json-patch+json')


def az_cl(w):
    """__TrAzCl: a checklist item (child Task tagged kit-checklist)."""
    return 'kit-checklist' in re.split(r';\s*', str(((w or {}).get('fields') or {}).get('System.Tags') or ''))


def _wi_url(i):
    return f"https://dev.azure.com/{setting('tracker.org', '')}/_apis/wit/workItems/{i}"


def _tail(u):
    return re.sub(r'^.*/', '', str(u or ''))


# ---- html: Markdown <-> HTML texts
_ENC = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}


def enc(s):
    """[Net.WebUtility]::HtmlEncode: & < > " ' and chars 160-255 as &#n;."""
    return ''.join(_ENC.get(c) or (f'&#{ord(c)};' if 160 <= ord(c) < 256 else c) for c in str(s or ''))


def html_runs(s):
    """__TrHtmlRuns: inline runs -> br / b / code / a, text HTML-encoded."""
    from ..markdown import md_inline
    out = []
    for r in md_inline(s):
        e, m = enc(r.get('text')), r.get('mark')
        out.append('<br>' if m == 'br' else f'<b>{e}</b>' if m == 'bold' else f'<code>{e}</code>' if m == 'code'
                   else f'<a href="{enc(r.get("url"))}">{e}</a>' if m == 'link' else e)
    return ''.join(out)


def to_html(t):
    """__TrHtml: Markdown -> HTML (tables, lists, divs)."""
    from ..markdown import from_markdown
    h = []
    for b in from_markdown(t):
        if b['type'] == 'table':
            h.append('<table>' + ''.join('<tr>' + ''.join(f"<{'td' if ri else 'th'}>{html_runs(c)}</{'td' if ri else 'th'}>" for c in row) + '</tr>'
                                         for ri, row in enumerate(b['rows'])) + '</table>')
        elif b['type'] == 'item':
            li = f"<li>{html_runs(b['text'])}</li></ul>"
            if h and h[-1].endswith('</ul>'):
                h[-1] = h[-1][:-5] + li
            else:
                h.append('<ul>' + li)
        else:
            h.append(f"<div>{html_runs(b['text'])}</div>")
    return ''.join(h)


def un_html_runs(s):
    """__TrUnHtmlRuns: a, b / strong, code back to Markdown; block ends -> new lines; tags dropped; entities decoded."""
    s = re.sub(r'(?is)<a\s[^>]*href="([^"]*)"[^>]*>(.*?)</a>', r'[\2](\1)', s)
    s = re.sub(r'(?i)</?(b|strong)>', '**', s)
    s = re.sub(r'(?i)</?code>', '`', s)
    s = re.sub(r'(?i)<br\s*/?>|</(p|div|li|h\d)>', '\n', s)
    s = re.sub(r'(?i)<li[^>]*>', '- ', s)
    return H.unescape(re.sub(r'<[^>]+>', '', s))


def un_html(t):
    """__TrUnHtml: HTML -> Markdown (tables, lists, marks), so a description splice keeps the rest as it was."""
    parts = []
    for p in re.split(r'(?is)(<table\b.*?</table>)', str(t or '')):
        if not re.match(r'(?is)^<table\b', p):
            parts.append(un_html_runs(p))
            continue
        rs = ['| ' + ' | '.join(re.sub(r'\n+', '<br>', un_html_runs(c.group(2)).strip().replace('|', '\\|'))
                                for c in re.finditer(r'(?is)<t([dh])[^>]*>(.*?)</t\1>', r.group(1))) + ' |'
              for r in re.finditer(r'(?is)<tr[^>]*>(.*?)</tr>', p)]
        if rs:
            parts.append('\n' + '\n'.join([rs[0], '|' + '---|' * (len(re.findall(r'(?<!\\)\|', rs[0])) - 1)] + rs[1:]) + '\n')
    return re.sub(r'\n\n+(?=\| )', '\n', ''.join(parts)).strip()


# ---- tracker: the azure verbs
def view(a, v=''):
    """Fetch Azure Boards work item details and relations mapped to canonical task shape."""
    j = az('GET', f"wit/workitems/{a['id']}?$expand=relations") or {}
    if not isinstance(j, dict) or not j.get('id'):
        return None
    f = j.get('fields') or {}

    def rel(t):
        return [_tail(r.get('url')) for r in j.get('relations') or [] if r.get('rel') == f'System.LinkTypes.Hierarchy-{t}']
    kids, subs = rel('Forward'), []
    if kids:
        rr = az('GET', f"wit/workitems?ids={','.join(kids)}&fields=System.Title,System.State,System.Tags") or {}
        subs = [{'id': str(w['id']), 'name': (w.get('fields') or {}).get('System.Title'), 'status': str((w.get('fields') or {}).get('System.State') or ''),
                 'url': T.url(w['id'])} for w in rr.get('value') or [] if not az_cl(w)]
    who = (f.get('System.AssignedTo') or {}).get('displayName') if isinstance(f.get('System.AssignedTo'), dict) else None
    return T.tr_tags({'id': str(j['id']), 'name': f.get('System.Title'), 'status': str(f.get('System.State') or ''), 'url': T.url(j['id']),
                      'parent': (rel('Reverse') or [None])[0], 'assignees': [who] if who else [], 'list': str(f.get('System.AreaPath') or ''),
                      'description': un_html(f.get('System.Description')), 'subtasks': subs}, re.split(r';\s*', str(f.get('System.Tags') or '')))


def status(a, v=''):
    az_set(a['id'], {'System.State': a.get('status')})
    return f"status of {a['id']}: {a.get('status')}"


def statuses(a, v=''):
    """The states of tracker.issueType: category Proposed -> open, Completed -> closed, others custom."""
    r = az('GET', f"wit/workitemtypes/{quote(str(setting('tracker.issueType', 'Task')), safe='')}/states") or {}
    return [{'name': str(s['name']), 'type': {'Proposed': 'open', 'Completed': 'closed'}.get(str(s.get('category') or ''), 'custom')}
            for s in r.get('value') or [] if s.get('name')]


def comment(a, v=''):
    az('POST', f"wit/workItems/{a['id']}/comments", {'text': to_html(a.get('text'))})
    return f"commented on {a['id']}"


def comments(a, v=''):
    r = az('GET', f"wit/workItems/{a['id']}/comments") or {}
    return [T.tr_comment((c.get('createdBy') or {}).get('displayName'), c.get('createdDate'), un_html(c.get('text')), c.get('id'))
            for c in (r.get('comments') or [] if isinstance(r, dict) else []) if c]


def comment_edit(a, v=''):
    az('PATCH', f"wit/workItems/{a['id']}/comments/{a['comment']}", {'text': to_html(a.get('text'))})
    return f"edited comment {a['comment']}"


def comment_delete(a, v=''):
    az('DELETE', f"wit/workItems/{a['id']}/comments/{a['comment']}")
    return f"deleted comment {a['comment']}"


def create(a, v=''):
    """Create a new Azure Boards work item (with optional parent link) and return created ID/URL."""
    pr = int(a['priority']) if re.fullmatch(r'[1-4]', str(a.get('priority') or '')) else None
    fs = {'System.Title': a.get('name'), 'System.Description': to_html(a.get('description')), 'System.AreaPath': a.get('list'),
          'System.AssignedTo': a.get('assignee'), 'Microsoft.VSTS.Common.Priority': pr}
    o = [{'op': 'add', 'path': f'/fields/{k}', 'value': x} for k, x in fs.items() if x]
    if a.get('parent'):
        o.append({'op': 'add', 'path': '/relations/-', 'value': {'rel': 'System.LinkTypes.Hierarchy-Reverse', 'url': _wi_url(a['parent'])}})
    t = az('POST', f"wit/workitems/${quote(str(setting('tracker.issueType', 'Task')), safe='')}", o, 'application/json-patch+json')
    if isinstance(t, dict) and t.get('id'):
        return {'id': str(t['id']), 'url': T.url(t['id'])}
    if T.DRY:
        return {'id': '<new>', 'url': ''}


def describe(a, v=''):
    az_set(a['id'], {'System.Description': to_html(a.get('text'))})
    return f"described {a['id']}"


def rename(a, v=''):
    az_set(a['id'], {'System.Title': a.get('name')})
    return f"renamed {a['id']}"


def labels(a, v=''):
    """Tags: System.Tags ('a; b'), the whole set written back."""
    r = az('GET', f"wit/workitems/{a['id']}?fields=System.Tags") or {}
    h = [x for x in re.split(r';\s*', str(((r.get('fields') or {}) if isinstance(r, dict) else {}).get('System.Tags') or '')) if x and x not in (a.get('remove') or [])]
    az_set(a['id'], {'System.Tags': '; '.join(h + [x for x in a.get('add') or [] if x and x not in h])})


def dependencies(a, v=''):
    """Waits on = Predecessor links (Dependency-Reverse); missing ones added in one PATCH; returns what it waits on now."""
    r = az('GET', f"wit/workitems/{a['id']}?$expand=relations") or {}
    have = [_tail(x.get('url')) for x in ((r.get('relations') or []) if isinstance(r, dict) else []) if x.get('rel') == 'System.LinkTypes.Dependency-Reverse']
    new = list(dict.fromkeys(str(x) for x in a.get('on') or [] if x and str(x) not in have))
    if new:
        az('PATCH', f"wit/workitems/{a['id']}", [{'op': 'add', 'path': '/relations/-', 'value': {'rel': 'System.LinkTypes.Dependency-Reverse', 'url': _wi_url(x)}}
                                                  for x in new], 'application/json-patch+json')
    return have + new


def move(a, v=''):
    """The old parent link out (top or a new parent), the new one in; list = area path."""
    r = az('GET', f"wit/workitems/{a['id']}?$expand=relations") or {}
    rels = (r.get('relations') or []) if isinstance(r, dict) else []
    o = [{'op': 'remove', 'path': f'/relations/{i}'} for i in range(len(rels) - 1, -1, -1)
         if str(rels[i].get('rel') or '') == 'System.LinkTypes.Hierarchy-Reverse' and (a.get('top') or a.get('parent'))]
    if a.get('parent'):
        o.append({'op': 'add', 'path': '/relations/-', 'value': {'rel': 'System.LinkTypes.Hierarchy-Reverse', 'url': _wi_url(a['parent'])}})
    if a.get('list'):
        o.append({'op': 'add', 'path': '/fields/System.AreaPath', 'value': a['list']})
    az('PATCH', f"wit/workitems/{a['id']}", o, 'application/json-patch+json')
    return f"moved {a['id']}{' to ' + a['list'] if a.get('list') else ''}{': top-level' if a.get('top') else (' under ' + str(a['parent'])) if a.get('parent') else ''}"


def attach(a, v=''):
    """Upload file attachment to Azure Boards and link it to work item a['id']."""
    u = az('POST', f"wit/attachments?fileName={quote(str(a.get('leaf') or ''), safe='')}", None, 'application/octet-stream', a['file'])
    az('PATCH', f"wit/workitems/{a['id']}", [{'op': 'add', 'path': '/relations/-', 'value': {'rel': 'AttachedFile', 'url': (u or {}).get('url') if isinstance(u, dict) else None}}],
       'application/json-patch+json')
    note = T.tr_note(a)
    return [x for x in (f"attached {a.get('leaf')} to {a['id']}", note) if x is not None]


def files(a, v=''):
    """The work item's AttachedFile relations (no comment link in the API) -> [{name, url, comment}]."""
    r = az('GET', f"wit/workitems/{a['id']}?$expand=relations") or {}
    return [{'name': str((x.get('attributes') or {}).get('name') or _tail(x['url'])), 'url': str(x['url']), 'comment': ''}
            for x in ((r.get('relations') or []) if isinstance(r, dict) else []) if isinstance(x, dict) and x.get('rel') == 'AttachedFile' and x.get('url')]


def assign(a, v=''):
    """tracker update -Assignee: System.AssignedTo takes a display name or 'Name <email>'; the one assignee."""
    az_set(a['id'], {'System.AssignedTo': a['assignee']})
    return f"assigned {a['id']}"


def image(a, v=''):
    """An inline description image: the PAT only to Azure DevOps hosts, no redirect followed."""
    if T.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    from ..os_ import auth
    hd = dict(auth('AZURE_DEVOPS_EXT_PAT', 'basic')) if os.environ.get('AZURE_DEVOPS_EXT_PAT') else {}
    return R.image_file('azure', a.get('url'), a.get('file'), hd, r'(^|\.)(dev\.azure\.com|visualstudio\.com)$')


def _q(s):
    return str(s or '').replace("'", "''")


def list_(a, v=''):
    """Query Azure Boards work items matching target status via WIQL."""
    q = (f"SELECT [System.Id] FROM workitems WHERE [System.TeamProject] = @project AND NOT [System.Tags] CONTAINS 'kit-checklist' AND [System.State] = "
         f"'{_q(a.get('status'))}'" + (f" AND [System.AreaPath] UNDER '{_q(a['list'])}'" if a.get('list') else ''))
    w = az('POST', 'wit/wiql?$top=200', {'query': q}) or {}
    ids = [str(x['id']) for x in (w.get('workItems') or [] if isinstance(w, dict) else []) if x.get('id')]
    if not ids:
        return []
    T.cut(200, len(ids) >= 200)
    r = az('GET', f"wit/workitems?ids={','.join(ids)}&fields=System.Title,System.AssignedTo") or {}
    out = []
    for x in r.get('value') or []:
        u = (x.get('fields') or {}).get('System.AssignedTo')
        out.append({'id': str(x['id']), 'name': str((x.get('fields') or {}).get('System.Title') or ''), 'status': a.get('status'),
                    'assignees': [T.tr_who(u.get('uniqueName'), u.get('displayName'))] if isinstance(u, dict) else []})
    return out


def owner(a, v=''):
    if a.get('name'):
        return a['name']
    return str(((az('GET', '/connectionData') or {}).get('authenticatedUser') or {}).get('providerDisplayName') or '')


def tag_prune(a, v=''):
    """The project's work item tags (wit/tags), each counted live by WIQL (any state); kit-checklist* kept."""
    pj = setting('tracker.project', '<tracker.project>')
    have = [t['name'] for t in ((az('GET', 'wit/tags') or {}).get('value') or []) if t.get('name') and not str(t['name']).startswith('kit-checklist')]

    def count(t):
        w = az('POST', 'wit/wiql', {'query': f"SELECT [System.Id] FROM workitems WHERE [System.TeamProject] = @project AND [System.Tags] CONTAINS '{_q(t)}'"})
        return len(w['workItems']) if isinstance(w, dict) and w.get('workItems') is not None else None
    return R.tag_prune_rows(pj, have, a.get('names') or [], count, lambda t: az('DELETE', f'wit/tags/{quote(t, safe="")}'))


def checklist(a, v=''):
    """The board checklist = child Task work items tagged kit-checklist + kit-checklist-<name>, keyed by the text before the first
    ' · '; tick = Completed state, untick = Proposed; prune: unwanted kit lines and repeats deleted (keepDone keeps done ones)."""
    tg = 'kit-checklist-' + re.sub(r'[\s;,]+', '-', str(a.get('name') or '').lower())

    def key(t):
        return str(t or '').split(' · ', 1)[0].strip()
    j = az('GET', f"wit/workitems/{a['id']}?$expand=relations") or {}
    if not isinstance(j, dict) or not j.get('id'):
        if T.DRY:
            return None
        raise RuntimeError(f"tracker (azure): {a['id']} not found")
    kids = [_tail(r.get('url')) for r in j.get('relations') or [] if r.get('rel') == 'System.LinkTypes.Hierarchy-Forward']
    mine = []
    if kids:
        rr = az('GET', f"wit/workitems?ids={','.join(kids)}&fields=System.Title,System.State,System.Tags") or {}
        mine = [w for w in rr.get('value') or [] if tg in re.split(r';\s*', str((w.get('fields') or {}).get('System.Tags') or ''))]
    sts = (az('GET', 'wit/workitemtypes/Task/states') or {}).get('value') or []
    closed = next((str(s['name']) for s in sts if s.get('category') == 'Completed'), '')
    opn = next((str(s['name']) for s in sts if s.get('category') == 'Proposed'), '')
    want = {key(w.get('text')): w for w in a.get('items') or []}
    have, n, rm = {}, 0, 0
    for i in mine:
        fi = i.get('fields') or {}
        k, dn = key(fi.get('System.Title')), str(fi.get('System.State') or '') == closed
        unw = a.get('prune') and k not in want and not re.search(r'\s', k) and ' · ' in str(fi.get('System.Title') or '') and not (a.get('keepDone') and dn)
        if unw or (a.get('prune') and k in have):
            az('DELETE', f"wit/workitems/{i['id']}")
            n += 1
            rm += 1 if unw else 0
        elif k not in have:
            have[k] = i
    for w in a.get('items') or []:
        i, ws = have.get(key(w.get('text'))), closed if w.get('done') else opn
        if not i:
            o = [{'op': 'add', 'path': '/fields/System.Title', 'value': w.get('text')}, {'op': 'add', 'path': '/fields/System.Tags', 'value': f'kit-checklist; {tg}'},
                 {'op': 'add', 'path': '/fields/System.AreaPath', 'value': (j.get('fields') or {}).get('System.AreaPath')},
                 {'op': 'add', 'path': '/relations/-', 'value': {'rel': 'System.LinkTypes.Hierarchy-Reverse', 'url': _wi_url(a['id'])}}]
            t = az('POST', 'wit/workitems/$Task', [x for x in o if x['value'] is not None], 'application/json-patch+json')
            n += 1
            if w.get('done') and isinstance(t, dict) and t.get('id'):
                az_set(t['id'], {'System.State': closed})   # a new item starts in the Proposed state
            continue
        fi, f = i.get('fields') or {}, {}
        if str(fi.get('System.Title') or '') != w.get('text'):
            f['System.Title'] = w.get('text')
        if (str(fi.get('System.State') or '') == closed) != bool(w.get('done')) and ws:
            f['System.State'] = ws
        if f:
            az_set(i['id'], f)
            n += 1
    md = T.from_markers(un_html((j.get('fields') or {}).get('System.Description')))
    nm = re.escape(str(a.get('name') or '').lower())
    sx = rf'(?s)\n*<!-- kit:{nm} -->.*?<!-- /kit:{nm} -->'
    if re.search(sx, md):   # the fallback's copy, now stale
        az_set(a['id'], {'System.Description': to_html(T.to_markers(re.sub(sx, '', md).strip()))})
    return f"checklist {a.get('name')} on {a['id']}: {n} change(s), {rm} removed"


adapters.register('tracker', 'azure', {
    'caps': {'linkMarkers': True},   # the description HTML escapes a <!-- kit:x --> comment into visible text; a zero-width link survives
    'url': lambda a, v='': f"https://dev.azure.com/{setting('tracker.org', '<tracker.org>')}/{setting('tracker.project', '<tracker.project>')}/_workitems/edit/{a['id']}",
    'view': view, 'status': status, 'statuses': statuses, 'comment': comment, 'comments': comments, 'comment-edit': comment_edit,
    'comment-delete': comment_delete, 'create': create, 'describe': describe, 'rename': rename, 'labels': labels, 'dependencies': dependencies,
    'move': move, 'attach': attach, 'files': files, 'assign': assign, 'image': image, 'list': list_, 'owner': owner, 'tag-prune': tag_prune, 'checklist': checklist,
})
