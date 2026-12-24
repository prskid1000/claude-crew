"""gitlab: GitLab / self-hosted GitLab through the glab CLI (port of kitlib/_kit/vendors/host_gitlab.py): git host (MRs, merge,
auto-merge, branch.protect), CI (pipelines, jobs, logs) and tracker (issues; status = a <tracker.statusLabelPrefix><name> label,
closed = a closed issue). Registers git-host/gitlab, ci/gitlab, tracker/gitlab at import (host.vendor, tracker.init load it).
Sections: L14-38 glab · L41-111 git-host · L114-207 ci · L210-452 tracker
Usage: import _kit.vendors.host_gitlab (no CLI). Exit codes: none (library)."""
import json, os, re
import urllib.parse

from .. import adapters, host, tracker
from ..clock import parse
from ..host import _list, _s, enc


# ---- glab: host and API calls
def gl_env():
    """__GlEnv: glab reads GITLAB_HOST: a self-hosted GitLab (git host or tracker) sets it before the first call."""
    gh = host.git_host()
    if not os.environ.get('GITLAB_HOST') and gh and gh != 'gitlab.com' and (host.host_type() == 'gitlab' or tracker.TYPE == 'gitlab'):
        os.environ['GITLAB_HOST'] = gh


def gp(a, rest, method='GET', fields=None, json_=False, res=False, log=False):
    """__Gp: glab api projects/<repo><rest>."""
    gl_env()
    return host.cli('glab', f"projects/{enc(a.get('repo'))}{rest}", method, fields, json_, res, log)


def gl_reason(r):
    """__GlReason: a job's failure_reason -> script | timeout | infra | canceled | unknown ('' when it did not fail)."""
    r = _s(r)
    if r == '':
        return ''
    for rx, k in ((r'^script_failure$', 'script'), ('timeout', 'timeout'),
                  (r'^(runner_|ci_quota|api_|scheduler_|data_integrity|archived_|unmet_prereq|missing_dependency|stale_schedule|no_matching_runner|environment_creation|deployment_rejected|stuck)', 'infra'),
                  ('cancel', 'canceled')):
        if re.search(rx, r, re.I):
            return k
    return 'unknown'


# ---- git-host: merge requests, repository, branch protection
def _mr_list(a, v):
    q = dict(a)
    if q.get('searchIn'):
        q['in'] = q['searchIn']   # searchIn: title | title,source_branch (GitLab in=)
    q.pop('searchIn', None)
    ks = sorted((k for k in q if k not in ('repo', 'type')), key=str.lower)
    return host.mr_rows(gp(a, '/merge_requests?' + '&'.join(f'{k}={enc(q[k])}' for k in ks)))


def _mr_merge(a, v):
    f = {'squash': str(a.get('method') == 'squash').lower(), 'should_remove_source_branch': str(host.delete_branch(a)).lower()}
    if a.get('sha'):
        f['sha'] = a['sha']
    if a.get('auto'):
        f['merge_when_pipeline_succeeds'] = 'true'
    return gp(a, f"/merge_requests/{a.get('n')}/merge", 'PUT', f)


def _protect(a, v):
    """branch.protect (the kit origin, bossy setup): ok | set | skip: no admin rights | failed: <why>; never loosens a rule."""
    r = gp(a, f"/protected_branches/{enc(a.get('branch'))}", res=True)
    no = f"skip: no admin rights on {a.get('repo')}"
    if not r:
        return 'failed: glab not found'
    if not r.code:
        return 'failed: protected but force push allowed: turn it off by hand' if (host.host_json(r.out) or {}).get('allow_force_push') else 'ok'
    why = f'{r.out} {r.err}'.strip()
    if re.search(r'\b403\b', why):
        return no
    if not re.search(r'404 (Branch )?Not Found', why, re.I):
        return f'failed: {why}'
    s = gp(a, '/protected_branches', 'POST', {'name': a.get('branch'), 'push_access_level': 40, 'merge_access_level': 40, 'allow_force_push': 'false'}, res=True)
    if not s:
        return 'failed: glab not found'
    if not s.code:
        return 'set'
    return no if re.search(r'\b40[34]\b', f'{s.out} {s.err}') else f"failed: {f'{s.out} {s.err}'.strip()}"


def _labels(a, v):
    gp(a, f"/merge_requests/{a.get('n')}", 'PUT', {'add_labels': ','.join(_s(x) for x in _list(a.get('labels')))}, json_=True)
    return {'labels': _list(a.get('labels'))}   # devtools.py mr_labels: the task's tags


def _whoami(a, v):
    gl_env()
    return _s((host.cli('glab', 'user') or {}).get('username'))


adapters.register('git-host', 'gitlab', {
    'mr.get': lambda a, v: gp(a, f"/merge_requests/{a.get('n')}"),
    'mr.list': _mr_list,
    'mr.changes': lambda a, v: gp(a, f"/merge_requests/{a.get('n')}/changes"),
    'mr.create': lambda a, v: gp(a, '/merge_requests', 'POST', {'source_branch': a.get('source'), 'target_branch': a.get('target'), 'title': a.get('title'),
                                                                'description': a.get('body'), 'remove_source_branch': host.delete_branch(a),
                                                                'squash': a.get('method') == 'squash'}, json_=True),
    'mr.update': lambda a, v: gp(a, f"/merge_requests/{a.get('n')}", 'PUT', {'title': a.get('title'), 'description': a.get('body')}, json_=True),
    'mr.labels': _labels,
    'mr.note': lambda a, v: {'note': (gp(a, f"/merge_requests/{a.get('n')}/notes", 'POST', {'body': a.get('body')}, json_=True) or {}).get('id')},
    'mr.merge': _mr_merge,
    'mr.unauto': lambda a, v: gp(a, f"/merge_requests/{a.get('n')}/cancel_merge_when_pipeline_succeeds", 'POST'),
    'mr.url': lambda a, v: f"https://{host.git_host()}/{a.get('repo')}/-/merge_requests/{a.get('n')}",
    # GitLab references: !<n> = an MR of a['repo']; URLs, [group/]project!<n>: core
    'mr.parseRef': lambda a, v: host.short_ref(a, r'^!(?P<n>\d+)$', 'gitlab'),
    'whoami': _whoami,
    'repo.base': lambda a, v: gp(a, f"/repository/merge_base?refs[]={enc(a.get('a'))}&refs[]={enc(a.get('b'))}"),
    'repo.commit': lambda a, v: gp(a, f"/repository/commits/{enc(a.get('ref'))}"),
    'repo.compare': lambda a, v: gp(a, f"/repository/compare?from={enc(a.get('from'))}&to={enc(a.get('to'))}{'&straight=true' if a.get('straight') else ''}"),
    'branch.protect': _protect,
})


# ---- ci: pipelines
def _jobs(a, v):
    out = []
    for j in host.mr_rows(gp(a, f"/pipelines/{a.get('id')}/jobs?per_page=100")):
        if j:
            j['reason'] = gl_reason(_s(j.get('failure_reason')))
            out.append(j)
    return out


def _failure(a, v):
    """Failed jobs only, server-side (scope[]=failed: no 100-job page miss); allowed failures last."""
    js = sorted((j for j in host.mr_rows(gp(a, f"/pipelines/{a.get('id')}/jobs?scope[]=failed&per_page=100")) if j), key=lambda j: bool(j.get('allow_failure')))
    if js:
        j = js[0]
        j['reason'] = gl_reason(_s(j.get('failure_reason')))
        return host.ci_failure(a, j)
    return None


def _log(a, v):
    l = gp(a, f"/jobs/{a.get('id')}/trace", log=True)
    if l is None:
        return None
    return '\n'.join(re.sub(r'^\S+Z \d+O ', '', x) for x in ('\n'.join(_s(y) for y in _list(l))).split('\n'))   # runner timestamp prefix off


def _parse_url(a, v):
    t = _s(a.get('text'))
    j = re.search(r'(?P<url>https?://[^\s)\]]+?/jobs/(?P<id>\d+))', t)
    p = re.search(r'/pipelines/(?P<id>\d+)', t)
    if not (j or p):
        return {}   # no match: {} as every ci adapter
    return {'url': j['url'] if j else '', 'job': j['id'] if j else '', 'run': p['id'] if p else ''}


def _status(a, v):
    if not a.get('sha'):
        return None   # no sha: never the project's newest pipeline (as the other hosts)
    p = (host.mr_rows(gp(a, f"/pipelines?sha={_s(a.get('sha'))}&per_page=1")) or [None])[0]
    return host.ci_stat(p['id'], p.get('status')) if isinstance(p, dict) and p.get('id') else None


def _config(a, v):
    from .. import net
    p = gp(a, '')
    if not isinstance(p, dict) or not p.get('id'):
        return None
    if p.get('only_allow_merge_if_pipeline_succeeds') or p.get('ci_config_path') or p.get('auto_devops_enabled'):
        return True
    r = gp(a, f"/repository/files/.gitlab-ci.yml?ref={enc(a.get('ref'))}", res=True)
    if not r:
        return None
    if not r.code:
        return True
    t = f'{r.out} {r.err}'
    return False if re.search(r'\b404\b', net.no_urls(t)) and 'file_name' not in t else None


def _live(a, v):
    """{sha}: the commit of the deploy job (a -like name) that ran last on the branch, over every try of every run; {why}: it cannot be told. A run's updated_at is never before the end of
    its jobs, so a run older than the last try found has none later (real runs, 2026-12-24)."""
    if re.search(r'[*?[]', a['job']):
        return {'why': 'deploys[].job is a pattern, not the name of one job'}
    runs, last = host.mr_rows(gp(a, f"/pipelines?ref={enc(a['ref'])}&per_page=100&order_by=updated_at")), None
    if [r for r in runs if r.get('status') not in ('success', 'failed', 'canceled', 'skipped')]:
        return {'why': 'a pipeline on the deploy branch has not finished'}
    for pl in runs:
        if last and parse(pl['updated_at']) < last[0]:
            break
        jobs = host.mr_rows(gp(a, f"/pipelines/{pl['id']}/jobs?per_page=100&include_retried=true"))
        fit = [j for j in jobs if host.job_like(j.get('name'), a['job'])]
        if len({j['name'] for j in fit}) > 1:
            return {'why': 'more than one job of a pipeline fits deploys[].job'}
        tries = [j for j in fit if j.get('started_at')]
        if len(jobs) >= 100 or [j for j in tries if not j.get('finished_at')]:
            return {'why': 'the jobs of a pipeline on the deploy branch cannot be read whole'}
        last = max([(parse(j['finished_at']), j['status'] == 'success', pl['sha']) for j in tries] + [last] * bool(last), default=None)
    else:
        if len(runs) >= 100:
            return {'why': 'the last deploy is not in the newest 100 pipelines'}
    return {'sha': last[2]} if last and last[1] else {'why': 'the last deploy job did not succeed' if last else 'no deploy job ran on the deploy branch'}


adapters.register('ci', 'gitlab', {
    'live': _live,
    'runs': lambda a, v: host.mr_rows(gp(a, f"/pipelines?ref={enc(a.get('ref'))}{('&sha=' + _s(a['sha'])) if a.get('sha') else ''}&per_page={a.get('per_page') or 20}")),
    'jobs': _jobs,
    'failure': _failure,
    'log': _log,
    'parseUrl': _parse_url,
    'status': _status,
    'config': _config,
})


# ---- tracker: GitLab issues
def _need(name):
    f = tracker.hook(name)
    if not f:
        raise NotImplementedError(f'tracker (gitlab): needs crafty.lib.task_items.{name} (area crafty)')
    return f


def tr_gl(method, path, body=None):
    """__TrGl: glab api -X <method> <path> [JSON body] -> parsed JSON; dry run: a DRYRUN line, None."""
    gl_env()
    a = ['api', '-X', method, path]
    if body is not None:
        if tracker.DRY:
            print(f"DRYRUN: glab api -X {method} {path}  body={tracker.tr_short(json.dumps(body, separators=(',', ':'), ensure_ascii=False))}")
            return None
        f = tracker.tr_temp(json.dumps(body, separators=(',', ':'), ensure_ascii=False))
        try:
            return tracker.tr_json(tracker.tr_cli('glab', a + ['-H', 'Content-Type: application/json', '--input', f]))
        finally:
            try:
                os.remove(f)
            except OSError:
                pass
    return tracker.tr_json(tracker.tr_cli('glab', a))


def tr_gl_path(i, sub=''):
    """__TrGlPath."""
    r, n = tracker.tr_ref(i)
    return f'projects/{urllib.parse.quote(r, safe="")}/issues/{n}{sub}'


def _lp():
    return tracker.label_prefix()


def _view(a, v):
    j = tr_gl('GET', tr_gl_path(a['id'])) or {}
    if not j.get('iid'):
        return None

    def sub(n):   # n: '<iid>' (this project) or '<project>#<iid>'
        s = tr_gl('GET', tr_gl_path(n if '#' in n else f"{tracker.tr_ref(a['id'])[0]}#{n}")) or {}
        return tracker.tr_tags(tracker.tr_sub(str(n), s.get('title'), tracker.tr_label_status(s.get('labels') or [], s.get('state') == 'closed'), s.get('web_url')), s.get('labels') or [])
    return tracker.tr_tags(tracker.tr_issue(j['iid'], j.get('title'), tracker.tr_label_status(j.get('labels') or [], j.get('state') == 'closed'), j.get('web_url'),
                                            [x.get('username') for x in j.get('assignees') or []], tracker.tr_ref(a['id'])[0], _s(j.get('description')), sub), j.get('labels') or [])


def _tr_status(a, v):
    p, name = tr_gl_path(a['id']), a.get('status')
    j = tr_gl('GET', p) or {}
    old = [x for x in j.get('labels') or [] if str(x).lower().startswith(_lp().lower()) and x != f'{_lp()}{name}']
    b = {}
    if old:
        b['remove_labels'] = ','.join(old)
    if tracker.tr_is_closed(name):
        b['state_event'] = 'close'
    else:
        b['add_labels'] = f'{_lp()}{name}'
        if j.get('state') == 'closed':
            b['state_event'] = 'reopen'
    res = tr_gl('PUT', p, b)
    return f"status of #{res['iid']}: {name}" if res else None


def _comment(a, v):
    res = tr_gl('POST', tr_gl_path(a['id'], '/notes'), {'body': a.get('text')})
    return f"commented on #{tracker.tr_ref(a['id'])[1]}" if res else None


def _comments(a, v):
    cs = []
    for pg in range(1, 51):   # param-ok: page bound (50 x 100 notes); past it the newest are dropped
        pl = [c for c in _list(tr_gl('GET', tr_gl_path(a['id'], f'/notes?sort=asc&per_page=100&page={pg}'))) if c]
        cs += pl
        if len(pl) < 100:
            break
    return [tracker.tr_comment((c.get('author') or {}).get('username'), c.get('created_at'), c.get('body'), c.get('id')) for c in cs if not c.get('system')]


def _create(a, v):
    r = tracker.tr_repo_of(a.get('list'))
    b = {'title': a.get('name'), 'description': tracker.tr_part_of(a) + _s(a.get('description'))}
    if a.get('priority'):
        b['labels'] = f"priority:{tracker.tr_prio(a['priority'])}"
    if a.get('assignee'):
        u = (_list(tr_gl('GET', f"users?username={urllib.parse.quote(_s(a['assignee']), safe='')}")) or [None])[0]
        if isinstance(u, dict) and u.get('id'):
            b['assignee_ids'] = [u['id']]
    t = tr_gl('POST', f'projects/{urllib.parse.quote(r, safe="")}/issues', b) or {}
    if t.get('iid'):
        iid = t['iid']
    elif tracker.DRY:
        iid = '<new>'
    else:
        return None
    if a.get('parent'):
        p = tr_gl_path(f"{r}#{re.sub(r'^.*#', '', _s(a['parent']))}")
        tr_gl('PUT', p, {'description': _s((tr_gl('GET', p) or {}).get('description')).rstrip() + f'\n- [ ] #{iid}'})
    return {'id': str(iid), 'url': t.get('web_url') or tracker.url(f'{r}#{iid}')}


def _assign(a):
    u = (_list(tr_gl('GET', f"users?username={urllib.parse.quote(_s(a['assignee']), safe='')}")) or [None])[0]
    if not (isinstance(u, dict) and u.get('id')):
        raise RuntimeError(f"tracker (gitlab) assign: no user '{a.get('assignee')}'")
    tr_gl('PUT', tr_gl_path(a['id']), {'assignee_ids': [u['id']]})
    return f"assigned #{tracker.tr_ref(a['id'])[1]}"


def _move(a, v):
    """move (K54): list = the issue move API to that project; parent = a task-list line on the parent (as create); top: refused."""
    r, n = tracker.tr_ref(a['id'])
    if a.get('top'):
        raise RuntimeError(f"tracker (gitlab) move: a subtask is a task-list line on its parent: remove '- [ ] #{n}' there by hand")
    if a.get('list') and a.get('parent'):
        raise RuntimeError('tracker (gitlab) move: -List and -Parent in two calls (the move gives a new number)')
    if a.get('list'):
        pid0 = (tr_gl('GET', f'projects/{urllib.parse.quote(tracker.tr_repo_of(a["list"]), safe="")}') or {}).get('id')
        t = tr_gl('POST', tr_gl_path(a['id'], '/move'), {'to_project_id': pid0}) or {}
        new = f" as #{t['iid']}" if t.get('iid') else ''
        return f"moved #{n} to {a['list']}{new}"
    m = re.match(r'^(?P<r>[^#]+)#\d+$', _s(a.get('parent')))
    pr = m['r'] if m else r   # a parent in another project: its project
    ref = f'#{n}' if pr == r else f'{r}#{n}'
    p = tr_gl_path(f"{pr}#{re.sub(r'^.*#', '', _s(a.get('parent')))}")
    b = _s((tr_gl('GET', p) or {}).get('description')).rstrip()
    if not re.search(rf'(?m)^- \[[ x]\] {re.escape(ref)}\b', b):
        tr_gl('PUT', p, {'description': b + f'\n- [ ] {ref}'})
    return f"moved #{n} under {a.get('parent')}"


def _image(a, v):
    """An inline upload (/uploads/<secret>/<file>): the project uploads API with the CLI's token, sent only to the GitLab host;
    else a plain GET (task-items Get-TrackerImageFile)."""
    if tracker.DRY:
        print(f"DRYRUN: GET {a.get('url')}")
        return {'why': 'dry run'}
    get = _need('tracker_image_file')
    m = re.search(r'(?:^|/)uploads/(?P<s>[0-9a-f]{32})/(?P<f>[^/?#]+)', _s(a.get('url')))
    if not m:
        return get(a.get('url'), a.get('file'))
    up = f"{m['s']}/{m['f']}"
    gl_env()
    eh = os.environ.get('GITLAB_HOST')
    gh = urllib.parse.urlsplit(eh if '://' in eh else f'https://{eh}').netloc if eh else 'gitlab.com'   # netloc keeps a self-hosted port
    from ..net import net_timeout
    from ..proc import run_exe
    tk = os.environ.get('GITLAB_TOKEN') or run_exe('glab', ['config', 'get', 'token', '--host', gh], timeout=net_timeout()).out.strip()   # never printed
    url = f"https://{gh}/api/v4/projects/{urllib.parse.quote(tracker.tr_ref(a['id'])[0], safe='')}/uploads/{up}"
    return get(url, a.get('file'), {'Authorization': f'Bearer {tk}'} if tk else {}, f'^{re.escape(gh)}$')


def _files(a, v):
    """Uploads (no per-issue list; the uploads API is project-wide, Maintainer): /uploads/<secret>/<file> links in the description
    and notes, relative to the project; /-/project/<id>/uploads/... (full_path) to the host -> [{name, url, comment}]."""
    j = tr_gl('GET', tr_gl_path(a['id'])) or {}
    pu = re.sub(r'/-/issues/\d+$', '', _s(j.get('web_url'))) or f"https://{host.git_host()}/{tracker.tr_ref(a['id'])[0]}"
    hu = (re.match(r'^https?://[^/]+', pu) or [''])[0]
    rx = r'\[([^\]]*)\]\(((?:https?://[^)\s]*?)?(?:/-/project/\d+)?/uploads/[0-9a-f]{32}/[^)\s]+)\)'
    texts = [('', _s(j.get('description')))] + [(_s(c.get('id')), _s(c.get('text'))) for c in _comments(a, v)]
    rows = [{'name': m[1], 'url': m[2] if '://' in m[2] else (hu if m[2].startswith('/-/project/') else pu) + m[2], 'comment': cid}
            for cid, t in texts for m in re.finditer(rx, t)]
    return list({r['url']: r for r in rows}.values())   # one row per upload, as linear


def _list_issues(a, v):
    q = 'state=closed' if tracker.tr_is_closed(a.get('status')) else f"state=opened&labels={urllib.parse.quote(_lp() + _s(a.get('status')), safe='')}"
    rows = _list(tr_gl('GET', f'projects/{urllib.parse.quote(tracker.tr_repo_of(a.get("list")), safe="")}/issues?{q}&per_page=100'))
    return [tracker.tr_row(str(x['iid']), _s(x.get('title')), a.get('status'), [tracker.tr_who(u.get('id'), u.get('username')) for u in x.get('assignees') or []])
            for x in rows if x and x.get('iid')]


def _deps(a, v):
    """waits on = an is_blocked_by issue link (GitLab Premium; refused on Free -> the description line)."""
    r, n = tracker.tr_ref(a['id'])

    def key(rp, iid):
        return str(iid) if rp.lower() == r.lower() else f'{rp}#{iid}'
    have = [key(re.sub(r'#\d+$', '', _s((x.get('references') or {}).get('full'))) or r, x.get('iid'))
            for x in _list(tr_gl('GET', tr_gl_path(a['id'], '/links'))) if x and _s(x.get('link_type')) == 'is_blocked_by']
    for x in _list(a.get('on')):
        m = re.match(r'^(?P<r>[^#\s]+)#(?P<n>\d+)$', _s(x))   # other/project#5: that project's issue
        orp, on = (m['r'], m['n']) if m else (r, re.sub(r'^.*#', '', _s(x)))
        if on and key(orp, on) not in have:
            tr_gl('POST', tr_gl_path(a['id'], '/links'), {'target_project_id': orp, 'target_issue_iid': on, 'link_type': 'is_blocked_by'})
            have.append(key(orp, on))
    return have


def _owner(a, v):
    u = tr_gl('GET', 'user') or {}
    return [_s(u.get('username')), str(u.get('id'))] if a.get('all') else _s(u.get('username'))


def _tag_prune(a, v):
    """Fetch repository labels with open issue/MR usage counts for `tracker tags prune`."""
    r = tracker.tracker_repo()
    if not r:
        raise RuntimeError('tracker (gitlab) tags prune: set tracker.repo')
    p = f'projects/{urllib.parse.quote(r, safe="")}/labels'
    have = []
    for pg in range(1, 51):
        pl = [x for x in _list(tr_gl('GET', f'{p}?per_page=100&page={pg}')) if x]
        have += [_s(x.get('name')) for x in pl if x.get('name')]
        if len(pl) < 100:
            break

    def count(t):
        l = tr_gl('GET', f'{p}/{urllib.parse.quote(t, safe="")}?with_counts=true') or {}
        if l.get('open_issues_count') is not None:
            return int(l['open_issues_count']) + int(l.get('closed_issues_count') or 0) + int(l.get('open_merge_requests_count') or 0)
        return None
    from .tracker_rest import tag_prune_rows
    return tag_prune_rows(r, have, _list(a.get('names')), count, lambda t: tr_gl('DELETE', f'{p}/{urllib.parse.quote(t, safe="")}'), _lp())


adapters.register('tracker', 'gitlab', {
    'url': lambda a, v: (lambda rn: f'https://{host.git_host()}/{rn[0]}/-/issues/{rn[1]}')(tracker.tr_ref(a['id'])),
    'view': _view,
    'status': _tr_status,
    'statuses': lambda a, v: _need('label_live')([x.get('name') for x in _list(tr_gl('GET', f'projects/{urllib.parse.quote(_s(a.get("scope")), safe="")}/labels?per_page=100')) if x]),
    'comment': _comment,
    # GitLab's checklist is a task list in the issue description
    'checklist': lambda a, v: _need('set_desc_checklist')(a.get('id'), a.get('name'), a.get('items'), keep_done=bool(a.get('keepDone'))),
    'comments': _comments,
    'comment-edit': lambda a, v: (tr_gl('PUT', tr_gl_path(a['id'], f"/notes/{a.get('comment')}"), {'body': a.get('text')}), f"edited comment {a.get('comment')}")[1],
    'comment-delete': lambda a, v: (tr_gl('DELETE', tr_gl_path(a['id'], f"/notes/{a.get('comment')}")), f"deleted comment {a.get('comment')}")[1],
    'create': _create,
    'describe': lambda a, v: (tr_gl('PUT', tr_gl_path(a['id']), {'description': a.get('text')}), f"described #{tracker.tr_ref(a['id'])[1]}")[1],
    'rename': lambda a, v: (tr_gl('PUT', tr_gl_path(a['id']), {'title': a.get('name')}), f"renamed #{tracker.tr_ref(a['id'])[1]}")[1],
    'assign': lambda a, v: _assign(a),
    'move': _move,
    'image': _image,
    'files': _files,
    'list': _list_issues,
    'dependencies': _deps,
    'labels': lambda a, v: tr_gl('PUT', tr_gl_path(a['id']), {'add_labels': ','.join(_s(x) for x in _list(a.get('add'))), 'remove_labels': ','.join(_s(x) for x in _list(a.get('remove')))}) and None,
    'owner': _owner,
    'tag-prune': _tag_prune,
    'caps': {'linkMarkers': True},   # zero-width link markers, as every tool adapter (owner 2026-12-03: hidden HTML comments never proven live)
})
