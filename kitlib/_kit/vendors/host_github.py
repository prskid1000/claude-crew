"""github: GitHub / GitHub Enterprise (port of kitlib/_kit/vendors/host_github.py) as git host (gh), CI (Actions, check runs,
commit statuses) and tracker (issues; status = a <tracker.statusLabelPrefix><name> label, closed = a closed issue).
Registers git-host/github, ci/github, tracker/github at import (host.vendor, tracker.init load it).
Sections: L16-55 gh · L58-291 tracker · L294-436 git-host · L439-527 ci
Usage: import _kit.vendors.host_github (no CLI). Exit codes: none (library)."""
import html, os, re, sys

from .. import adapters, host, tracker
from ..clock import MIN, parse
from ..config import value
from ..host import _list, _s, enc

_ST = {'body_html': None}


# ---- gh: host, env, CLI and API calls
def gh_host():
    """__GhHost: githubHost, else a GitHub git host (GHE: the origin host), else github.com."""
    gh = host.git_host()
    return _s(value('githubHost', gh if host.host_type() == 'github' and not re.search('gitlab', gh or '', re.I) else 'github.com'))


def gh_env():
    """__GhEnv: gh reads GH_HOST: a GitHub Enterprise origin sets it before the first call."""
    if host.host_type() == 'github' and not os.environ.get('GH_HOST') and gh_host() != 'github.com':
        os.environ['GH_HOST'] = gh_host()


def gh_cli(args):
    """__GhCli: a gh tracker call (tracker.tr_cli)."""
    gh_env()
    return tracker.tr_cli('gh', args)


def gh_api(path, method='GET', fields=None, json_=False, log=False):
    """__GhApi: gh api <path> -> parsed JSON."""
    gh_env()
    return host.cli('gh', path, method, fields, json_, log=log)


def gh(args):
    """__Gh: gh <args> with connect retries; a failure warns -> the ExeResult."""
    from .. import net
    from ..proc import run_exe
    gh_env()
    r = net.retry(lambda: run_exe('gh', args, net.net_timeout()), connect=True)
    if r.code:
        host._warn(f"githost: gh {' '.join(str(x) for x in args[:2])} failed: {r.err}")
    return r


def _gh_fail(what, r):
    """A failed gh call as host._fail counts it: lost on the network, or refused."""
    from .. import net
    host._fail(f'{what}: {_s(r.err).strip()}', r.timed_out or net.transient(_s(r.err)))


# ---- tracker: GitHub issues
def _need(name):
    f = tracker.hook(name)
    if not f:
        raise NotImplementedError(f'tracker (github): needs crafty.lib.task_items.{name} (area crafty)')
    return f


def tr_body(args, text):
    """__TrGhBody: a gh issue call with --body-file (dry run: --body)."""
    if tracker.DRY:
        return gh_cli(args + ['--body', text])
    f = tracker.tr_temp(_s(text))
    try:
        return gh_cli(args + ['--body-file', f])
    finally:
        try:
            os.remove(f)
        except OSError:
            pass


def _lp():
    return tracker.label_prefix()


def _names(labels):
    return [x.get('name') for x in labels or [] if isinstance(x, dict)]


def _view(a, v):
    r, n = tracker.tr_ref(a['id'])
    j = tracker.tr_json(gh_cli(['issue', 'view', n, '-R', r, '--json', 'number,title,state,url,labels,assignees,body'])) or {}
    if not j.get('number'):
        return None

    def sub(x):   # x: '<n>' (this repo) or '<repo>#<n>'
        sr, sn = tracker.tr_ref(x) if '#' in x else (r, x)
        s = tracker.tr_json(gh_cli(['issue', 'view', sn, '-R', sr, '--json', 'number,title,state,labels'])) or {}
        return tracker.tr_tags(tracker.tr_sub(str(x), s.get('title'), tracker.tr_label_status(_names(s.get('labels')), s.get('state') == 'CLOSED'), tracker.url(f'{sr}#{sn}')), _names(s.get('labels')))
    return tracker.tr_tags(tracker.tr_issue(j['number'], j.get('title'), tracker.tr_label_status(_names(j.get('labels')), j.get('state') == 'CLOSED'), j.get('url'),
                                            [x.get('login') for x in j.get('assignees') or []], r, _s(j.get('body')), sub), _names(j.get('labels')))


def _tr_status(a, v):
    r, n = tracker.tr_ref(a['id'])
    name = a.get('status')
    j = tracker.tr_json(gh_cli(['issue', 'view', n, '-R', r, '--json', 'state,labels'])) or {}
    old = [x for x in _names(j.get('labels')) if str(x).lower().startswith(_lp().lower()) and x != f'{_lp()}{name}']
    edit = ['issue', 'edit', n, '-R', r]
    for o in old:
        edit += ['--remove-label', o]
    if tracker.tr_is_closed(name):
        if old:
            gh_cli(edit)
        return gh_cli(['issue', 'close', n, '-R', r])
    if j.get('state') == 'CLOSED':
        gh_cli(['issue', 'reopen', n, '-R', r])
    gh_cli(['label', 'create', f'{_lp()}{name}', '-R', r, '--force', '--color', 'ededed'])
    return gh_cli(edit + ['--add-label', f'{_lp()}{name}'])


def _comments(a, v):
    r, n = tracker.tr_ref(a['id'])
    out = []
    for c in _list((tracker.tr_json(gh_cli(['issue', 'view', n, '-R', r, '--json', 'comments'])) or {}).get('comments')):
        if c:
            m = re.search(r'#issuecomment-(\d+)', _s(c.get('url')))
            out.append(tracker.tr_comment((c.get('author') or {}).get('login'), c.get('createdAt'), c.get('body'), m.group(1) if m else None))
    return out


def _comment_rest(a, method):
    r = tracker.tr_ref(a['id'])[0]
    word = 'edited' if method == 'PATCH' else 'deleted'
    if tracker.DRY:
        return f"DRYRUN: gh api -X {method} repos/{r}/issues/comments/{a.get('comment')}"
    gh_env()
    x = host.cli('gh', f"repos/{r}/issues/comments/{a.get('comment')}", method, {'body': a.get('text')} if method == 'PATCH' else {}, json_=method == 'PATCH', res=True)
    if not x or x.code:
        raise RuntimeError(f"tracker (github): comment {a.get('comment')} not {word}: {x.err if x else ''}")
    return f"{word} comment {a.get('comment')}"


def _create(a, v):
    r = tracker.tr_repo_of(a.get('list'))
    c = ['issue', 'create', '-R', r, '--title', a.get('name')]
    if a.get('assignee'):
        c += ['--assignee', a['assignee']]
    if a.get('priority'):
        pl = f"priority:{tracker.tr_prio(a['priority'])}"
        gh_cli(['label', 'create', pl, '-R', r, '--force', '--color', 'ededed'])
        c += ['--label', pl]
    out = _s(tr_body(c, tracker.tr_part_of(a) + _s(a.get('description'))))
    m = re.search(r'/issues/(\d+)', out)
    if m:
        num = m.group(1)
    elif tracker.DRY:
        num = '<new>'
    else:
        return None
    if a.get('parent'):   # task-list line = subtask
        m = re.match(r'^(?P<r>[^#]+)#\d+$', _s(a['parent']))
        pn, pr = re.sub(r'^.*#', '', _s(a['parent'])), m['r'] if m else r   # a parent in another project: its project
        ref = f'#{num}' if pr == r else f'{r}#{num}'
        got = tracker.tr_json(gh_cli(['issue', 'view', pn, '-R', pr, '--json', 'body']))
        if got is None and not tracker.DRY:   # an edit now would replace the parent's text by one line
            print(f'WARNING: tracker (github): {ref} created; parent {pr}#{pn} was not read: add its task-list line by hand', file=sys.stderr)
        else:
            tr_body(['issue', 'edit', pn, '-R', pr], _s((got or {}).get('body')).rstrip() + f'\n- [ ] {ref}')
    u = re.search(r'(https://\S+/issues/\d+)', out)
    return {'id': str(num), 'url': u.group(1) if u else tracker.url(f'{r}#{num}')}


def _assign(a):
    """tracker update -Assignee: the one assignee (the current ones come off, as on gitlab / jira)."""
    r, n = tracker.tr_ref(a['id'])
    j = tracker.tr_json(gh_cli(['issue', 'view', n, '-R', r, '--json', 'assignees'])) or {}
    old = [x.get('login') for x in j.get('assignees') or [] if x.get('login') and x.get('login') != a.get('assignee')]
    return gh_cli(['issue', 'edit', n, '-R', r, '--add-assignee', a.get('assignee')] + (['--remove-assignee', ','.join(old)] if old else []))


def _move(a, v):
    """move (K54): list = gh issue transfer; parent = a task-list line on the parent (as create); top: refused."""
    r, n = tracker.tr_ref(a['id'])
    if a.get('top'):
        raise RuntimeError(f"tracker (github) move: a subtask is a task-list line on its parent: remove '- [ ] #{n}' there by hand")
    if a.get('list') and a.get('parent'):
        raise RuntimeError('tracker (github) move: -List and -Parent in two calls (the transfer gives a new number)')
    if a.get('list'):
        out = gh_cli(['issue', 'transfer', n, tracker.tr_repo_of(a['list']), '-R', r])
        return f"moved #{n} to {a['list']}: {out}"
    m = re.match(r'^(?P<r>[^#]+)#(?P<n>\d+)$', _s(a.get('parent')))
    pr, pn = (m['r'], m['n']) if m else (r, re.sub(r'^.*#', '', _s(a.get('parent'))))   # a parent in another repo: its repo
    ref = f'#{n}' if pr == r else f'{r}#{n}'
    b = _s((tracker.tr_json(gh_cli(['issue', 'view', pn, '-R', pr, '--json', 'body'])) or {}).get('body')).rstrip()
    if not re.search(rf'(?m)^- \[[ x]\] {re.escape(ref)}\b', b):
        tr_body(['issue', 'edit', pn, '-R', pr], b + f'\n- [ ] {ref}')
    return f'moved #{n} under #{pn}'


def _image(a, v):
    """An inline image: user-attachments need a login; the issue's rendered body names each by a signed githubusercontent URL
    holding the asset id (no token). Else a plain GET."""
    if tracker.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    u = _s(a.get('url'))
    m = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', u)
    if m:
        aid = m.group(0)
        r, n = tracker.tr_ref(a['id'])
        if not _ST['body_html'] or _ST['body_html']['id'] != a['id']:   # one call per task
            _ST['body_html'] = {'id': a['id'], 'html': _s(gh_cli(['api', f'repos/{r}/issues/{n}', '-H', 'Accept: application/vnd.github.full+json', '--jq', '.body_html']))}
        sg = next((x for x in (html.unescape(s) for s in re.findall(r'<img[^>]+src="([^"]+)"', _ST['body_html']['html']))
                   if re.match(r'^https://[^/]*githubusercontent\.com/', x) and aid in x), None)
        if sg:
            u = sg
    return _need('tracker_image_file')(u, a.get('file'))


def _list_issues(a, v):
    c = ['issue', 'list', '-R', tracker.tr_repo_of(a.get('list')), '--limit', '200', '--json', 'number,title,assignees']
    c += ['--state', 'closed'] if tracker.tr_is_closed(a.get('status')) else ['--state', 'open', '--label', f"{_lp()}{a.get('status')}"]
    return [tracker.tr_row(str(x['number']), _s(x.get('title')), a.get('status'), [tracker.tr_who(u.get('login'), u.get('login')) for u in x.get('assignees') or []])
            for x in _list(tracker.tr_json(gh_cli(c))) if x and x.get('number')]


def _deps(a, v):
    """waits on = issue dependencies 'blocked by' (REST; the blocker by its issue id) -> what it waits on ('<n>' here, '<repo>#<n>' elsewhere)."""
    r, n = tracker.tr_ref(a['id'])

    def key(rp, num):
        return str(num) if rp.lower() == r.lower() else f'{rp}#{num}'
    have = [key(re.sub(r'^.*/repos/', '', _s(x.get('repository_url'))) or r, x['number'])
            for x in _list(tracker.tr_json(gh_cli(['api', f'repos/{r}/issues/{n}/dependencies/blocked_by']))) if isinstance(x, dict) and x.get('number')]
    for x in _list(a.get('on')):
        m = re.match(r'^(?P<r>[^#\s]+)#(?P<n>\d+)$', _s(x))   # other/repo#5: that repo's issue
        orp, on = (m['r'], m['n']) if m else (r, re.sub(r'^.*#', '', _s(x)))
        if on and key(orp, on) not in have:
            iid = _s(gh_cli(['api', f'repos/{orp}/issues/{on}', '--jq', '.id'])).strip()
            gh_cli(['api', '-X', 'POST', f'repos/{r}/issues/{n}/dependencies/blocked_by', '-F', f'issue_id={iid}'])
            have.append(key(orp, on))
    return have


def _labels(a, v):
    r, n = tracker.tr_ref(a['id'])
    for l in [x for x in _list(a.get('add')) if x]:
        gh_cli(['label', 'create', l, '-R', r, '--force', '--color', 'ededed'])
        gh_cli(['issue', 'edit', n, '-R', r, '--add-label', l])
    for l in [x for x in _list(a.get('remove')) if x]:
        gh_cli(['issue', 'edit', n, '-R', r, '--remove-label', l])


def _tag_prune(a, v):
    """tag-prune: the repo's labels, each counted live (issues + PRs, any state) by search."""
    import urllib.parse
    r = tracker.tracker_repo()
    if not r:
        raise RuntimeError('tracker (github) tags prune: set tracker.repo')
    have = [x for x in _names(_list(tracker.tr_json(gh_cli(['label', 'list', '-R', r, '--limit', '1000', '--json', 'name'])))) if x]

    def count(t):
        sq = urllib.parse.quote(f'repo:{r} label:"{t}"', safe='')
        return (tracker.tr_json(gh_cli(['api', f'search/issues?q={sq}&per_page=1'])) or {}).get('total_count')
    from .tracker_rest import tag_prune_rows
    return tag_prune_rows(r, have, _list(a.get('names')), count, lambda t: gh_cli(['label', 'delete', t, '-R', r, '--yes']), _lp())


adapters.register('tracker', 'github', {
    'url': lambda a, v: (lambda rn: f'https://{gh_host()}/{rn[0]}/issues/{rn[1]}')(tracker.tr_ref(a['id'])),
    'view': _view,
    'status': _tr_status,
    # a repo's states: open / closed + its status labels (task-items __TrLabelLive)
    'statuses': lambda a, v: _need('label_live')(_names(_list(tracker.tr_json(gh_cli(['label', 'list', '-R', a.get('scope'), '--limit', '200', '--json', 'name']))))),
    'comment': lambda a, v: (lambda rn: tr_body(['issue', 'comment', rn[1], '-R', rn[0]], a.get('text')))(tracker.tr_ref(a['id'])),
    'checklist': lambda a, v: _need('set_desc_checklist')(a.get('id'), a.get('name'), a.get('items'), keep_done=bool(a.get('keepDone'))),
    'comments': _comments,
    'comment-edit': lambda a, v: _comment_rest(a, 'PATCH'),
    'comment-delete': lambda a, v: _comment_rest(a, 'DELETE'),
    'create': _create,
    'describe': lambda a, v: (lambda rn: tr_body(['issue', 'edit', rn[1], '-R', rn[0]], a.get('text')))(tracker.tr_ref(a['id'])),
    'rename': lambda a, v: (lambda rn: gh_cli(['issue', 'edit', rn[1], '-R', rn[0], '--title', a.get('name')]))(tracker.tr_ref(a['id'])),
    'assign': lambda a, v: _assign(a),
    'move': _move,
    'image': _image,
    'list': _list_issues,
    'dependencies': _deps,
    'labels': _labels,
    'tag-prune': _tag_prune,
    'owner': lambda a, v: _s(gh_cli(['api', 'user', '--jq', '.login'])),
    'caps': {'linkMarkers': True},   # zero-width link markers, as every tool adapter (owner 2026-12-03: hidden HTML comments never proven live)
})


# ---- git-host: pull requests, repos, branch protection
def gh_pr(a):
    """__GhPr: a PR as the kit's MR."""
    return host.gh_mr(gh_api(f"repos/{a.get('repo')}/pulls/{a.get('n')}"))


def _mr_labels(a, v):
    n = host.fails()
    gh_api(f"repos/{a.get('repo')}/issues/{a.get('n')}/labels", 'POST', {'labels': _list(a.get('labels'))}, json_=True)
    return {'labels': _list(a.get('labels'))} if host.fails() == n else None   # refused: the caller writes the Tags line


def _mr_list(a, v):
    stt = {'opened': 'open', 'merged': 'closed', 'closed': 'closed'}.get(_s(a.get('state')), 'all')
    if a.get('search'):
        st = ' is:merged' if a.get('state') == 'merged' else (' is:open' if a.get('state') == 'opened' else '')
        q = f"repo:{a.get('repo')} is:pr {a['search']} in:title{st}"
        nums = list(dict.fromkeys(x.get('number') for x in host.mr_rows(gh_api(f'search/issues?q={enc(q)}&per_page=50'), 'items') if x.get('number')))
        if 'source_branch' in _s(a.get('searchIn')):   # search head: only matches a branch prefix: the newest PRs' refs, anywhere in the name
            nums += [p['number'] for p in host.mr_rows(gh_api(f"repos/{a.get('repo')}/pulls?state={stt}&per_page=100"))
                     if p.get('number') and _s(a['search']).lower() in _s((p.get('head') or {}).get('ref')).lower() and p['number'] not in nums]
        prs = [gh_api(f"repos/{a.get('repo')}/pulls/{n}") for n in nums]
    else:
        sb = _s(a.get('source_branch'))
        base = f"repos/{a.get('repo')}/pulls?state={stt}&per_page={a.get('per_page') or 100}{('&base=' + enc(a['target_branch'])) if a.get('target_branch') else ''}"
        if a.get('order_by') == 'updated_at':
            base += '&sort=updated&direction=desc'
        if int(a.get('page') or 1) > 1:
            base += f"&page={a['page']}"
        own = f"{_s(a.get('repo')).split('/')[0]}:{sb}" if sb and ':' not in sb else sb   # head=<owner>:<branch>: the server filters past page 1
        prs = host.mr_rows(gh_api(base + (f'&head={enc(own)}' if own else '')))
        if not prs and own != sb:   # a fork's PR (head owner = the fork): the unfiltered page, filtered below
            prs = host.mr_rows(gh_api(base))
    out, ua = [], parse(a.get('updated_after'))
    for m in (host.gh_mr(p) for p in prs):
        if not m or (a.get('state') == 'merged' and m['state'] != 'merged'):
            continue
        if a.get('source_branch') and ':' not in _s(a['source_branch']) and m['source_branch'] != a['source_branch']:
            continue
        if ua and not ((parse(m.get('updated_at')) or MIN) >= ua):
            continue
        out.append(m)
    return out


def _mr_merge(a, v):
    x = ['pr', 'merge', _s(a.get('n')), '-R', a.get('repo'), f"--{a['method'] if a.get('method') in ('merge', 'rebase') else 'squash'}"]
    if host.delete_branch(a):
        x.append('--delete-branch')
    if a.get('sha'):
        x += ['--match-head-commit', a['sha']]
    if a.get('auto'):   # never gh's --auto: it merges at once unless GitHub blocks the PR (merge state UNSTABLE: checks run or failed, none required)
        m = gh_pr(a)
        if not m:
            return None
        if a.get('sha') and m['sha'] != a['sha']:
            host._fail(f"gh pr merge {a.get('n')}: its head is {m['sha'] or 'unknown'}, not {a['sha']}")
            return None
        if w := host.wait_green(a, m):
            return w
        if not a.get('sha'):
            x += ['--match-head-commit', m['sha']]
    r = gh(x)
    if r.code:   # a refused merge: None + LAST_FAILED, as the other git hosts
        _gh_fail(f"gh pr merge {a.get('n')}", r)
        return None
    return gh_pr(a)


def _unauto(a, v):
    """GitHub's own auto-merge off (a person may have set it); the kit's waits are not on GitHub."""
    m = gh_pr(a)
    if not (m or {}).get('merge_when_pipeline_succeeds'):
        return m
    r = gh(['pr', 'merge', _s(a.get('n')), '-R', a.get('repo'), '--disable-auto'])
    if r.code:
        _gh_fail(f"gh pr merge {a.get('n')} --disable-auto", r)
    return gh_pr(a)


def _protect(a, v):
    """branch.protect (the kit origin, bossy setup): ok | set | skip: no admin rights | failed: <why>; never loosens a rule."""
    gh_env()
    p = f"repos/{a.get('repo')}/branches/{enc(a.get('branch'))}/protection"
    r = host.cli('gh', p, res=True)
    no = f"skip: no admin rights on {a.get('repo')}"
    if not r:
        return 'failed: gh not found'
    if not r.code:
        g = host.host_json(r.out) or {}
        bad = (g.get('allow_force_pushes') or {}).get('enabled') or (g.get('allow_deletions') or {}).get('enabled')
        return 'failed: protected but force push or deletion allowed: turn them off by hand' if bad else 'ok'
    why = _s(r.err).strip()
    if not re.search('Branch not protected', why, re.I):
        return no if re.search(r'HTTP 40[34]', why) else f'failed: {why}'
    s = host.cli('gh', p, 'PUT', {'required_status_checks': None, 'enforce_admins': True, 'required_pull_request_reviews': None, 'restrictions': None,
                                  'allow_force_pushes': False, 'allow_deletions': False}, json_=True, res=True)
    if not s:
        return 'failed: gh not found'
    if not s.code:
        return 'set'
    return no if re.search(r'HTTP 40[34]', _s(s.err)) else f'failed: {_s(s.err).strip()}'


def _whoami(a, v):
    gh_env()
    return _s((host.cli('gh', 'user') or {}).get('login'))


def _base(a, v):
    c = gh_api(f"repos/{a.get('repo')}/compare/{enc(a.get('a'))}...{enc(a.get('b'))}") or {}
    return host.commit_obj((c.get('merge_base_commit') or {}).get('sha'))


def _commit(a, v):
    c = gh_api(f"repos/{a.get('repo')}/commits/{enc(a.get('ref'))}") or {}
    return host.commit_obj(c.get('sha'), ((c.get('commit') or {}).get('committer') or {}).get('date'))


def _compare(a, v):
    c = gh_api(f"repos/{a.get('repo')}/compare/{enc(a.get('from'))}...{enc(a.get('to'))}")
    return host.compared(host.files(host.mr_rows(c, 'files')), 300) if c else None   # param-ok: GitHub's own cap


adapters.register('git-host', 'github', {
    'mr.get': lambda a, v: gh_pr(a),
    'mr.list': _mr_list,
    'mr.changes': lambda a, v: host.changed(host.files(host.mr_rows(gh_api(f"repos/{a.get('repo')}/pulls/{a.get('n')}/files?per_page=100")))),
    'mr.create': lambda a, v: host.gh_mr(gh_api(f"repos/{a.get('repo')}/pulls", 'POST', {'head': a.get('source'), 'base': a.get('target'), 'title': a.get('title'), 'body': a.get('body')}, json_=True)),
    'mr.update': lambda a, v: host.gh_mr(gh_api(f"repos/{a.get('repo')}/pulls/{a.get('n')}", 'PATCH', {'title': a.get('title'), 'body': a.get('body')}, json_=True)),
    'mr.labels': _mr_labels,
    'mr.note': lambda a, v: {'note': (gh_api(f"repos/{a.get('repo')}/issues/{a.get('n')}/comments", 'POST', {'body': a.get('body')}, json_=True) or {}).get('id')},
    'mr.merge': _mr_merge,
    'mr.unauto': _unauto,
    'mr.url': lambda a, v: f"https://{gh_host()}/{a.get('repo')}/pull/{a.get('n')}",
    # autolinked references: #7, GH-7 in a['repo']; URLs, owner/repo#7: core
    'mr.parseRef': lambda a, v: host.short_ref(a, r'^(?:#|GH-)(?P<n>\d+)$', 'github'),
    'whoami': _whoami,
    'repo.base': _base,
    'repo.commit': _commit,
    'repo.compare': _compare,
    'branch.protect': _protect,
})


# ---- ci: Actions runs, check runs, statuses
def _cw(x):
    return host.ci_word(x.get('conclusion') if x.get('conclusion') is not None else x.get('status'))


def _runs(a, v):
    p = gh_api(f"repos/{a.get('repo')}/actions/runs?branch={enc(a.get('ref'))}{('&head_sha=' + _s(a['sha'])) if a.get('sha') else ''}&per_page={a.get('per_page') or 20}")
    return [host.ci_run(x.get('id'), x.get('head_sha'), _cw(x), x.get('created_at'), x.get('updated_at')) for x in host.mr_rows(p, 'workflow_runs') if x]


def _jobs(a, v):
    return [host.ci_job(x.get('id'), x.get('name'), _cw(x), x.get('completed_at'), {'failure': 'script', 'timed_out': 'timeout', 'cancelled': 'canceled'}.get(_s(x.get('conclusion')), ''))
            for x in _all(f"repos/{a.get('repo')}/actions/runs/{a.get('id')}/jobs", 'jobs')]


def _failure(a, v):
    """GitHub's own job conclusion -> reason + its failed step; excerpt = the check-run failure annotations, else the log."""
    j = next((x for x in _all(f"repos/{a.get('repo')}/actions/runs/{a.get('id')}/jobs", 'jobs') if _s(x.get('conclusion')) in ('failure', 'timed_out')), None)
    if not j:
        return None
    f = host.ci_failure(a, {'id': j.get('id'), 'name': j.get('name'), 'web_url': j.get('html_url'), 'failure_reason': _s(j.get('conclusion')),
                            'reason': 'timeout' if j.get('conclusion') == 'timed_out' else 'script'})
    if not f:
        return None
    an =[f"{x.get('path')}:{x.get('start_line')} {x.get('message')}" for x in _list(gh_api(f"repos/{a.get('repo')}/check-runs/{j.get('id')}/annotations?per_page=50"))
          if isinstance(x, dict) and x.get('annotation_level') == 'failure']
    if an:
        f['excerpt'] = '\n'.join(an[-8:])
    f['step'] = _s(next((s.get('name') for s in j.get('steps') or [] if _s(s.get('conclusion')) in ('failure', 'timed_out')), ''))
    return f


def _parse_url(a, v):
    t = _s(a.get('text'))
    m = re.search(r'(?P<url>https?://[^\s)\]]+?/actions/runs/(?P<run>\d+)/job(?:s)?/(?P<id>\d+))', t)
    if m:
        return {'url': m['url'], 'job': m['id'], 'run': m['run']}
    r = re.search(r'/actions/runs/(\d+)', t)
    return {'url': '', 'job': '', 'run': r.group(1)} if r else {}   # no match: {} as every ci adapter


def _all(path, key):
    """Every row of a commit's or a run's list, page by page: green needs them all; a page that failed or is missing: counted as failed."""
    got, p, top, seen = [], None, 0, set()   # top: the most any page announced; seen: a repeated or shifted row counts once
    for pg in range(1, 11):   # param-ok: page bound (1000 rows, GitHub's own check-run limit)
        p = gh_api(f"{path}?per_page=100{f'&page={pg}' if pg > 1 else ''}")
        rows = host.mr_rows(p, key)
        got += [x for x in rows if not (x and x.get('id') in seen)]
        seen |= {x['id'] for x in rows if x and x.get('id')}
        top = max(top, int((p.get('total_count') if isinstance(p, dict) else 0) or 0))
        if len(rows) < 100 or 0 < top <= len(got):
            break
    return [x for x in host.mr_rows({**(p if isinstance(p, dict) else {}), 'total_count': top, key: got}, key, whole=True) if x]


def _status(a, v):
    if not a.get('sha'):
        return None
    cr = _all(f"repos/{a.get('repo')}/commits/{a['sha']}/check-runs", 'check_runs')
    cs = _all(f"repos/{a.get('repo')}/commits/{a['sha']}/status", 'statuses')
    st = host.ci_roll([('running' if x.get('status') != 'completed' else host.ci_word(x.get('conclusion'))) for x in cr] + [host.ci_word(x.get('state')) for x in cs])
    if not st:
        return None
    if st in ('success', 'skipped') and any(x.get('status') != 'completed' for x in host.mr_rows(gh_api(f"repos/{a.get('repo')}/actions/runs?head_sha={a['sha']}&per_page=100"), 'workflow_runs') if x):
        st = 'running'   # a run's later jobs (needs) register no check before their turn
    ids = [m.group(1) for m in (re.search(r'/runs/(\d+)', _s(x.get('details_url'))) for x in cr) if m]
    return host.ci_stat(ids[0] if ids else None, st)


def _config(a, v):
    from .. import net
    gh_env()
    r = host.cli('gh', f"repos/{a.get('repo')}/contents/.github/workflows?ref={enc(a.get('ref'))}", res=True)
    if r is None:
        return None
    if not r.code:
        return True
    return False if re.search(r'\b404\b|Not Found', net.no_urls(f'{r.out} {r.err}')) else None


adapters.register('ci', 'github', {
    'runs': _runs,
    'jobs': _jobs,
    'log': lambda a, v: gh_api(f"repos/{a.get('repo')}/actions/jobs/{a.get('id')}/logs", log=True),
    'failure': _failure,
    'parseUrl': _parse_url,
    'status': _status,
    'config': _config,
})
