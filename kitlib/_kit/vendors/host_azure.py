"""azure: Azure DevOps Repos git host + Azure Pipelines CI (port of kitlib/_kit/vendors/host_azure.py; gitHostType / ci
azure): REST 7.1, repo = org/project/repo, env AZURE_DEVOPS_EXT_PAT (basic); auto-complete = merge-when-green.
Registers git-host/azure, ci/azure at import.
Sections: L14-177 git-host · L180-262 ci
Usage: import _kit.vendors.host_azure (no CLI). Exit codes: none (library)."""
import json, re

from .. import adapters, host
from ..clock import MIN, parse
from ..config import dig as _g, value
from ..host import _list, _s, enc


# ---- git-host: pull requests, repos, branch policies

def _parts(repo):
    return (_s(repo).split('/', 2) + ['', ''])[:3]


def az(repo, path, method='GET', body=None, log=False):
    """__Az: <org>/<project>/_apis/<path> ({repo} = the encoded repo; a path starting / = org level) + api-version=7.1."""
    o, p, r = _parts(repo)
    u = f"{o}/{'' if path.startswith('/') else p + '/'}_apis/{path.lstrip('/').replace('{repo}', enc(r))}"
    return host.rest('https://dev.azure.com', 'AZURE_DEVOPS_EXT_PAT', 'basic', method, f"{u}{'&' if '?' in u else '?'}api-version=7.1", body, log=log)


def az_sha(repo, ref):
    """__AzSha: a 40-hex sha as is, else the branch head."""
    if re.match(r'^[0-9a-f]{40}$', _s(ref)):
        return ref
    return (_list((az(repo, f'git/repositories/{{repo}}/refs?filter=heads/{enc(ref)}') or {}).get('value')) or [{}])[0].get('objectId')


def az_mr(p):
    """__AzMr: a pull request -> mr_obj; None without an id."""
    if not isinstance(p, dict) or not p.get('pullRequestId'):
        return None
    ms = p.get('mergeStatus')
    return host.mr_obj({'iid': p['pullRequestId'], 'title': p.get('title'), 'state': {'active': 'opened', 'completed': 'merged'}.get(p.get('status'), 'closed'),
                        'source_branch': re.sub('^refs/heads/', '', _s(p.get('sourceRefName'))), 'target_branch': re.sub('^refs/heads/', '', _s(p.get('targetRefName'))),
                        'sha': _g(p, 'lastMergeSourceCommit', 'commitId'), 'merge_commit_sha': _g(p, 'lastMergeCommit', 'commitId'),
                        'merged_at': p.get('closedDate') if p.get('status') == 'completed' else None, 'updated_at': p.get('closedDate') or p.get('creationDate'),
                        'draft': bool(p.get('isDraft')), 'has_conflicts': ms == 'conflicts', 'detailed_merge_status': 'conflict' if ms == 'conflicts' else _s(ms),
                        'merge_when_pipeline_succeeds': bool(p.get('autoCompleteSetBy')), 'web_url': f"{_g(p, 'repository', 'webUrl')}/pullrequest/{p['pullRequestId']}",
                        'author': _s(_g(p, 'createdBy', 'uniqueName')), 'description': _s(p.get('description'))})


def _pr(a, tail=''):
    return f"git/repositories/{{repo}}/pullrequests/{a.get('n')}{tail}"


def _mr_list(a, v):
    st = {'opened': 'active', 'merged': 'completed', 'closed': 'abandoned'}.get(_s(a.get('state')), 'all')
    q = (f"searchCriteria.status={st}&$top={a.get('per_page') or 100}"
         f"{('&searchCriteria.sourceRefName=refs/heads/' + enc(a['source_branch'])) if a.get('source_branch') else ''}"
         f"{('&searchCriteria.targetRefName=refs/heads/' + enc(a['target_branch'])) if a.get('target_branch') else ''}")
    out, rows = [], host.mr_rows(az(a.get('repo'), f'git/repositories/{{repo}}/pullrequests?{q}'), 'value')
    if a.get('whole') and len(rows) >= 100:
        host._fail('only the newest 100 pull requests came')
    for m in map(az_mr, rows):
        if not m:
            continue
        q = _s(a.get('search')).lower()   # searchIn title,source_branch: the branch name matches too
        if q and q not in _s(m['title']).lower() and not ('source_branch' in _s(a.get('searchIn')) and q in _s(m['source_branch']).lower()):
            continue
        if a.get('updated_after') and not (m.get('updated_at') and (parse(m['updated_at']) or MIN) >= (parse(a['updated_after']) or MIN)):
            continue
        if a.get('author_username') and m.get('author') != a['author_username']:
            continue
        out.append(m)
    return out


def _changes(a, v):
    its = host.mr_rows(az(a.get('repo'), _pr(a, '/iterations').replace('pullrequests', 'pullRequests')), 'value', some=True)   # every pull request has one
    ce = its and host.mr_rows(az(a.get('repo'), _pr(a, f"/iterations/{its[-1].get('id')}/changes").replace('pullrequests', 'pullRequests')), 'changeEntries')
    return host.changed([{'new_path': _s(_g(x, 'item', 'path')).lstrip('/'), 'old_path': _s(x.get('originalPath') or _g(x, 'item', 'path')).lstrip('/')} for x in ce])


def _merge(a, v):
    sha = (az_mr(az(a.get('repo'), _pr(a))) or {}).get('sha')
    if a.get('sha') and sha != a['sha']:   # auto-complete takes no commit: compared here, a later push is the sweep's (track rearm)
        host._fail(f"azure merge {a.get('n')}: its head is {sha or 'unknown'}, not {a['sha']}")
        return None
    b = {'completionOptions': {'mergeStrategy': {'merge': 'noFastForward', 'rebase': 'rebase'}.get(_s(a.get('method')), 'squash'), 'deleteSourceBranch': host.delete_branch(a)}}
    if a.get('auto'):
        b['autoCompleteSetBy'] = {'id': _g(az(a.get('repo'), '/connectionData'), 'authenticatedUser', 'id')}
    else:
        b['status'] = 'completed'
        b['lastMergeSourceCommit'] = {'commitId': sha}
    return az_mr(az(a.get('repo'), _pr(a), 'PATCH', b))


def _whoami(a, v):
    """The token's user (uniqueName = a PR's createdBy.uniqueName); no repo: the first configured repo names the organization."""
    rr = a.get('repo') or host.host_project(_s(next((r.get('name') for r in value('repos', []) or [] if isinstance(r, dict) and r.get('name')), '')), raw=True)
    u = _g(az(rr, '/connectionData'), 'authenticatedUser') or {}
    ac = re.search(r'"Account":\{[^}]*"\$value":"([^"]+)"', json.dumps(u, separators=(',', ':'), ensure_ascii=False))
    return _s(ac.group(1) if ac else u.get('providerDisplayName'))


def _base(a, v):
    r = a.get('repo')
    c = (_list((az(r, f"git/repositories/{{repo}}/commits/{az_sha(r, a.get('a'))}/mergebases?otherCommitId={az_sha(r, a.get('b'))}") or {}).get('value')) or [{}])[0]
    return host.commit_obj(c.get('commitId'))


def _commit(a, v):
    s = az_sha(a.get('repo'), a.get('ref'))
    c = az(a.get('repo'), f'git/repositories/{{repo}}/commits/{s}') if s else None
    return host.commit_obj(_g(c, 'commitId'), _g(c, 'committer', 'date'))


def _compare(a, v):
    def t(r):
        return 'commit' if re.match(r'^[0-9a-f]{40}$', _s(r)) else 'branch'
    c = az(a.get('repo'), f"git/repositories/{{repo}}/diffs/commits?baseVersion={enc(a.get('from'))}&baseVersionType={t(a.get('from'))}"
                          f"&targetVersion={enc(a.get('to'))}&targetVersionType={t(a.get('to'))}")
    if not c:
        return None
    rows = host.mr_rows(c, 'changes')   # folders count in the page of 100
    return host.compared([host.diff_file(_s(_g(x, 'item', 'path')).lstrip('/'), _s(x.get('sourceServerItem') or _g(x, 'item', 'path')).lstrip('/'))
                          for x in rows if _g(x, 'item', 'gitObjectType') != 'tree'], more=len(rows) >= 100)   # param-ok: Azure's default page


def _protect(a, v):
    """branch.protect: deny ForcePush (bit 8) on the branch to [project]\\Contributors (Git Repositories namespace); ok when any
    deny of it is set; pushes stay open; never loosens one."""
    o, p, _r = _parts(a.get('repo'))
    ns = '2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87'
    rp = az(a.get('repo'), 'git/repositories/{repo}') or {}
    if not rp.get('id'):
        return host.protect_fail(a.get('repo'))
    tok = f"repoV2/{_g(rp, 'project', 'id')}/{rp['id']}/refs/heads/" + '/'.join(x.encode('utf-16-le').hex() for x in _s(a.get('branch')).split('/'))
    acl = az(a.get('repo'), f'/accesscontrollists/{ns}?token={enc(tok)}')
    if acl is None:
        return host.protect_fail(a.get('repo'))
    if any(int(d) & 8 for d in re.findall(r'"deny":(\d+)', json.dumps(acl, separators=(',', ':')))):
        return 'ok'
    ids = _list((host.rest('https://vssps.dev.azure.com', 'AZURE_DEVOPS_EXT_PAT', 'basic', 'GET',
                           f"{o}/_apis/identities?searchFilter=General&filterValue={enc(f'[{p}]' + chr(92) + 'Contributors')}&queryMembership=None&api-version=7.1") or {}).get('value'))
    did = (ids[0] if ids else {}).get('descriptor')
    if not did:
        return host.protect_fail(a.get('repo'))
    if az(a.get('repo'), f'/accesscontrolentries/{ns}', 'POST', {'token': tok, 'merge': True, 'accessControlEntries': [{'descriptor': did, 'allow': 0, 'deny': 8}]}) is None:
        return host.protect_fail(a.get('repo'))
    return 'set'


def _mr_url(a, v):
    o, p, r = _parts(a.get('repo'))
    return f"{host.host_set('url', 'https://dev.azure.com')}/{o}/{p}/_git/{r}/pullrequest/{a.get('n')}"


adapters.register('git-host', 'azure', {
    'mr.get': lambda a, v: az_mr(az(a.get('repo'), _pr(a))),
    'mr.list': _mr_list,
    'mr.update': lambda a, v: az_mr(az(a.get('repo'), _pr(a), 'PATCH', {'title': a.get('title'), 'description': a.get('body')})),
    'mr.changes': _changes,
    'mr.create': lambda a, v: az_mr(az(a.get('repo'), 'git/repositories/{repo}/pullrequests', 'POST', {'sourceRefName': f"refs/heads/{a.get('source')}",
                                                                                                     'targetRefName': f"refs/heads/{a.get('target')}",
                                                                                                     'title': a.get('title'), 'description': a.get('body')})),
    'mr.labels': lambda a, v: ([az(a.get('repo'), _pr(a, '/labels').replace('pullrequests', 'pullRequests'), 'POST', {'name': l}) for l in _list(a.get('labels'))],
                               {'labels': _list(a.get('labels'))})[1],
    'mr.note': lambda a, v: {'note': (az(a.get('repo'), _pr(a, '/threads').replace('pullrequests', 'pullRequests'), 'POST',
                                         {'comments': [{'parentCommentId': 0, 'content': a.get('body'), 'commentType': 1}], 'status': 'active'}) or {}).get('id')},
    'mr.merge': _merge,
    'mr.unauto': lambda a, v: az_mr(az(a.get('repo'), _pr(a), 'PATCH', {'autoCompleteSetBy': {'id': '00000000-0000-0000-0000-000000000000'}})),
    'mr.url': _mr_url,
    # mentions: !7 = a PR of a['repo'] (#7 = a work item); URLs, proj/repo!7: core
    'mr.parseRef': lambda a, v: host.short_ref(a, r'^!(?P<n>\d+)$', 'azure'),
    'whoami': _whoami,
    'repo.base': _base,
    'repo.commit': _commit,
    'repo.compare': _compare,
    'branch.protect': _protect,
})


# ---- ci: Azure Pipelines builds (job id = <build id>/<log id>)
def _word(x, done_key, state_key):
    return host.ci_word(x.get(done_key) if x.get(state_key) == 'completed' else x.get(state_key))


def _runs(a, v):
    rid = (az(a.get('repo'), 'git/repositories/{repo}') or {}).get('id')
    p = az(a.get('repo'), f"build/builds?repositoryId={rid}&repositoryType=TfsGit&branchName=refs/heads/{enc(a.get('ref'))}&$top={a.get('per_page') or 20}")
    rs = [host.ci_run(x.get('id'), x.get('sourceVersion'), _word(x, 'result', 'status'), x.get('queueTime'), x.get('finishTime') or x.get('queueTime')) for x in host.mr_rows(p, 'value') if x]
    if a.get('whole') and len(rs) >= 100:   # an older one may have run again
        host._fail('only the newest 100 builds came')
    return [r for r in rs if not a.get('sha') or r['sha'] == a['sha']]


def _timeline(repo, b):
    t = az(repo, f'build/builds/{b}/timeline')   # None: a build not begun has none (or a failed read, counted)
    return [x for x in host.mr_rows(t, 'records') if x] if t is not None else []


def _why(rc, j):
    """A failed Job's error issues (its own and its tasks') -> (messages, reason timeout | infra | script); not failed: ([], '' or canceled)."""
    if j.get('result') != 'failed':
        return [], 'canceled' if j.get('result') == 'canceled' else ''
    er = [_s(i.get('message')) for x in rc if x.get('id') == j.get('id') or x.get('parentId') == j.get('id') for i in _list(x.get('issues')) if isinstance(i, dict) and i.get('type') == 'error']
    t = ' '.join(er)
    return er, 'timeout' if re.search(r'ran longer than the maximum time|timed out|timeout', t, re.I) else ('infra' if re.search(r'lost communication|no agent|agent.*(offline|request)', t, re.I) else 'script')


def _jobs(a, v):
    rc = _timeline(a.get('repo'), a.get('id'))
    return [host.ci_job(f"{a.get('id')}/{_g(x, 'log', 'id')}", x.get('name'), _word(x, 'result', 'state'), x.get('finishTime'), _why(rc, x)[1]) for x in rc if x.get('type') == 'Job']


def _failure(a, v):
    """The timeline's failed Job and the error issues of it and its tasks: reason from them, excerpt = the issues, else the log."""
    rc = _timeline(a.get('repo'), a.get('id'))
    j = next((x for x in rc if x.get('type') == 'Job' and x.get('result') == 'failed'), None)
    if not j:
        return None
    er, why = _why(rc, j)
    lg = next((_g(x, 'log', 'id') for x in [j] + [y for y in rc if y.get('parentId') == j.get('id') and y.get('result') == 'failed'] if _g(x, 'log', 'id')), None)   # no job log: its failed task's
    jb = {'id': f"{a.get('id')}/{_s(lg)}", 'name': j.get('name'), 'failure_reason': _s(j.get('result')), 'reason': why}
    f = host.ci_failure(a, jb) if lg else {'job': j.get('name'), 'id': _s(a.get('id')), 'url': '', 'reason': why, 'raw': _s(j.get('result')), 'excerpt': ''}
    if f and er:
        f['excerpt'] = '\n'.join(er[-8:])
    return f


def _parse_url(a, v):
    m = re.search(r'(?P<url>https?://[^\s)\]]+?/(?P<op>[^/\s]+/[^/\s]+)/_build/results\?[^\s)\]]*?buildId=(?P<n>\d+)[^\s)\]]*)', _s(a.get('text')))
    if not m:
        return {}
    n = m['n']
    jm = re.search(r'[?&]j=(?P<j>[0-9a-fA-F-]{36})', m['url'])
    lg = next((_g(x, 'log', 'id') for x in _timeline(f"{m['op']}/_", n) if x.get('id') == jm['j']), None) if jm else None
    return {'url': m['url'], 'run': n, 'job': f'{n}/{lg}' if lg else ''}


def _status(a, v):
    b = (host.mr_rows(az(a.get('repo'), f"build/builds?branchName=refs/pull/{a['n']}/merge&$top=1"), 'value') or [{}])[0] if a.get('n') else {}
    if b and b.get('id'):
        return host.ci_stat(b['id'], _word(b, 'result', 'status'))
    if a.get('sha'):
        st = host.ci_roll([host.ci_word(x.get('state')) for x in host.mr_rows(az(a.get('repo'), f"git/repositories/{{repo}}/commits/{a['sha']}/statuses"), 'value') if x])
        if st:
            return host.ci_stat(None, st)
    return None


def _config(a, v):
    d = az(a.get('repo'), f"build/definitions?repositoryId={(az(a.get('repo'), 'git/repositories/{repo}') or {}).get('id')}&repositoryType=TfsGit")
    return None if d is None else bool(host.mr_rows(d, 'value'))


adapters.register('ci', 'azure', {
    'runs': _runs,
    'jobs': _jobs,
    'log': lambda a, v: (lambda b, l: az(a.get('repo'), f'build/builds/{b}/logs/{l}', log=True))(*(_s(a.get('id')).split('/', 1) + [''])[:2]),
    'failure': _failure,
    'parseUrl': _parse_url,
    'status': _status,
    'config': _config,
})
