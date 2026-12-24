"""gitea: Gitea / Forgejo git host + Gitea Actions CI (port of kitlib/_kit/vendors/host_gitea.py; gitHostType / ci gitea): REST v1
(gitHostApi.url, default https://<gitHost>/api/v1; env GITEA_TOKEN). Registers git-host/gitea, ci/gitea at import.
Sections: L12-135 git-host · L138-190 ci
Usage: import _kit.vendors.host_gitea (no CLI). Exit codes: none (library)."""
import re

from .. import adapters, host
from ..clock import MIN, parse
from ..host import _list, _s, enc


# ---- git-host: pull requests, repos, branch protection

def gt(path, method='GET', body=None, probe=False):
    """__Gt: a Gitea REST call."""
    return host.rest(f'https://{host.git_host()}/api/v1', 'GITEA_TOKEN', 'token', method, path, body, probe)


def _mr_list(a, v):
    st = {'opened': 'open', 'merged': 'closed', 'closed': 'closed'}.get(_s(a.get('state')), 'all')
    sb, tb = _s(a.get('source_branch')), _s(a.get('target_branch'))
    prs = []   # a branch or text filter pages on (MAX_RESPONSE_ITEMS 50): a client filter on one page missed older PRs
    for pg in range(1, 21 if sb or a.get('search') else 2):   # param-ok: page bound (20 x 50 PRs)
        pl = [p for p in host.mr_rows(gt(f"repos/{a.get('repo')}/pulls?state={st}&limit=50{f'&page={pg}' if pg > 1 else ''}")) if p]
        prs += pl
        if len(pl) < 50:   # Gitea's default MAX_RESPONSE_ITEMS; a lower server cap stops at page 1 (settings/api would tell)
            break
    sin, out = 'source_branch' in _s(a.get('searchIn')), []
    for m in (host.gh_mr(p) for p in prs):
        if not m or (a.get('state') in ('merged', 'closed') and m['state'] != a['state']):
            continue
        if (sb and m['source_branch'] != sb) or (tb and m['target_branch'] != tb):
            continue
        q = _s(a.get('search')).lower()
        if q and q not in _s(m['title']).lower() and not (sin and q in _s(m['source_branch']).lower()):
            continue
        if a.get('updated_after') and not (m.get('updated_at') and (parse(m['updated_at']) or MIN) >= (parse(a['updated_after']) or MIN)):
            continue
        if a.get('author_username') and m.get('author') != a['author_username']:
            continue
        out.append(m)
    return out


def _merge(a, v):
    if a.get('auto'):   # never merge_when_checks_succeed: without required checks it merges at once (IsPullCommitStatusPass)
        m = host.gh_mr(gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}"))
        if not m:
            return None
        if a.get('sha') and m['sha'] != a['sha']:
            host._fail(f"gitea merge {a.get('n')}: its head is {m['sha'] or 'unknown'}, not {a['sha']}")
            return None
        if w := host.wait_green(a, m):
            return w
    n = host.fails()
    gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}/merge", 'POST', {'Do': a['method'] if a.get('method') in ('merge', 'rebase') else 'squash',
                                                                  'delete_branch_after_merge': host.delete_branch(a), 'head_commit_id': _s(a.get('sha') or (m['sha'] if a.get('auto') else ''))})
    if host.fails() != n:   # a refused merge: None (net.http set LAST_FAILED / LAST_ERROR), never the open PR
        return None
    return host.gh_mr(gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}"))


def _unauto(a, v):
    """A merge scheduled on Gitea off; a 404: none is, the kit's own waits are not there."""
    if gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}/merge", 'DELETE', probe=True) is None:
        host._fail(f"gitea merge {a.get('n')}: its scheduled merge could not be cancelled")
    return host.gh_mr(gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}"))


def _labels(a, v):
    """A PR is an issue: labels by name on its index; a missing repo label is made first (as GitHub does)."""
    have = []
    for pg in range(1, 21):   # MAX_RESPONSE_ITEMS = 50
        lb = [x for x in _list(gt(f"repos/{a.get('repo')}/labels?limit=50&page={pg}")) if x]
        have += [_s(x.get('name')) for x in lb]
        if len(lb) < 50:
            break
    for l in [x for x in _list(a.get('labels')) if x and _s(x) not in have]:
        gt(f"repos/{a.get('repo')}/labels", 'POST', {'name': _s(l), 'color': '#ededed'})
    gt(f"repos/{a.get('repo')}/issues/{a.get('n')}/labels", 'POST', {'labels': _list(a.get('labels'))})
    return {'labels': _list(a.get('labels'))}


def _base(a, v):
    c = gt(f"repos/{a.get('repo')}/compare/{enc(a.get('b'))}...{enc(a.get('a'))}")
    if c is None:
        return None
    mb = _s((c.get('merge_base_commit') or {}).get('sha'))
    if mb:   # a server that names it (GitHub-shaped compare); else the oldest commit's parent (linear history)
        return host.commit_obj(mb)
    if 'total_commits' not in c:   # no compare
        return None
    if not c['total_commits']:
        return host.commit_obj(a.get('a'))
    first = sorted(_list(c.get('commits')), key=lambda x: _s(x.get('created')))[0]
    return host.commit_obj(((first.get('parents') or [{}])[0]).get('sha'))


def _commit(a, v):
    c = (_list(gt(f"repos/{a.get('repo')}/commits?sha={enc(a.get('ref'))}&limit=1&stat=false")) or [{}])[0] or {}
    return host.commit_obj(c.get('sha'), ((c.get('commit') or {}).get('committer') or {}).get('date'))


def _protect(a, v):
    """branch.protect: a protection rule, pushes on, force push off; never loosens one."""
    from .. import net
    bp = gt(f"repos/{a.get('repo')}/branch_protections/{enc(a.get('branch'))}")
    if bp:
        return 'failed: protected but force push allowed: turn it off by hand' if bp.get('enable_force_push') else 'ok'
    if getattr(net, 'HTTP_CODE', 0) != 404:
        return host.protect_fail(a.get('repo'))
    if gt(f"repos/{a.get('repo')}/branch_protections", 'POST', {'rule_name': a.get('branch'), 'branch_name': a.get('branch'), 'enable_push': True, 'enable_force_push': False}) is None:
        return host.protect_fail(a.get('repo'))
    return 'set'


adapters.register('git-host', 'gitea', {
    'mr.get': lambda a, v: host.gh_mr(gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}")),
    'mr.list': _mr_list,
    'mr.update': lambda a, v: host.gh_mr(gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}", 'PATCH', {'title': a.get('title'), 'body': a.get('body')})),
    'mr.changes': lambda a, v: host.changed(host.files(host.mr_rows(gt(f"repos/{a.get('repo')}/pulls/{a.get('n')}/files?limit=100"))), 50),   # MAX_RESPONSE_ITEMS
    'mr.create': lambda a, v: host.gh_mr(gt(f"repos/{a.get('repo')}/pulls", 'POST', {'head': a.get('source'), 'base': a.get('target'), 'title': a.get('title'), 'body': a.get('body')})),
    'mr.note': lambda a, v: {'note': (gt(f"repos/{a.get('repo')}/issues/{a.get('n')}/comments", 'POST', {'body': a.get('body')}) or {}).get('id')},   # a PR is an issue
    'mr.merge': _merge,
    'mr.unauto': _unauto,
    'mr.url': lambda a, v: f"https://{host.git_host()}/{a.get('repo')}/pulls/{a.get('n')}",
    'mr.labels': _labels,
    # automatically linked references: #7, !7 in a['repo']; URLs, owner/repo#7: core
    'mr.parseRef': lambda a, v: host.short_ref(a, r'^[#!](?P<n>\d+)$', 'gitea'),
    'whoami': lambda a, v: _s((gt('user') or {}).get('login')),
    'repo.base': _base,
    'repo.commit': _commit,
    'repo.compare': lambda a, v: (lambda c: {'diffs': host.files(host.mr_rows(c, 'files'))} if c else None)(gt(f"repos/{a.get('repo')}/compare/{enc(a.get('from'))}...{enc(a.get('to'))}")),
    'branch.protect': _protect,
})


# ---- ci: Gitea Actions tasks + commit statuses (no job log API: the log is the run link)
def _tasks(repo):
    return [x for x in host.mr_rows(gt(f'repos/{repo}/actions/tasks?limit=50'), 'workflow_runs') if x]


def _failure(a, v):
    t = next((x for x in _tasks(a.get('repo')) if _s(x.get('id')) == _s(a.get('id')) and _s(x.get('status')) in ('failure', 'cancelled')), None)
    if not t:
        return None
    return host.ci_failure(a, {'id': t.get('id'), 'name': t.get('name'), 'web_url': f"https://{host.git_host()}/{a.get('repo')}/actions/runs/{t.get('run_number')}",
                               'failure_reason': _s(t.get('status')), 'reason': 'canceled' if t.get('status') == 'cancelled' else 'script'})


def _log(a, v):
    """No job log API: the run page, by the task's run_number (the runs URL takes it, not the task id)."""
    t = next((x for x in _tasks(a.get('repo')) if _s(x.get('id')) == _s(a.get('id'))), None)
    return f"no log API on Gitea: see https://{host.git_host()}/{a.get('repo')}/actions/runs/{t.get('run_number') if t else a.get('id')}"


def _parse_url(a, v):
    m = re.search(r'(?P<url>https?://[^\s)\]]+?/(?P<repo>[^/\s]+/[^/\s]+)/actions/runs/(?P<n>\d+)(?:/jobs/(?P<j>\d+))?)', _s(a.get('text')))
    if not m:
        return {}
    tk = sorted((x for x in _tasks(m['repo']) if _s(x.get('run_number')) == m['n']), key=lambda x: int(x.get('id') or 0))
    ix = int(m['j']) if m['j'] else 0
    i = _s(tk[ix].get('id')) if ix < len(tk) else ''
    return {'url': m['url'], 'run': i, 'job': i if m['j'] else ''}


def _status(a, v):
    if not a.get('sha'):
        return None
    s = gt(f"repos/{a.get('repo')}/commits/{a['sha']}/status")   # null: no status on it
    st = host.ci_roll([host.ci_word(x.get('status')) for x in (host.mr_rows(s, 'statuses') if s is not None else [])])
    return host.ci_stat(None, st) if st else None


def _config(a, v):
    r = [gt(f"repos/{a.get('repo')}/contents/{d}?ref={enc(a.get('ref'))}", probe=True) for d in ('.gitea/workflows', '.github/workflows')]
    return True if True in r else (None if None in r else False)


adapters.register('ci', 'gitea', {
    'runs': lambda a, v: [host.ci_run(x.get('id'), x.get('head_sha'), host.ci_word(x.get('status')), x.get('created_at'), x.get('updated_at'), x.get('url'))
                          for x in _tasks(a.get('repo')) if x.get('head_branch') == a.get('ref') and (not a.get('sha') or x.get('head_sha') == a['sha'])],
    'jobs': lambda a, v: [host.ci_job(x.get('id'), x.get('name'), host.ci_word(x.get('status')), x.get('updated_at'), {'failure': 'script', 'cancelled': 'canceled'}.get(_s(x.get('status')), ''))
                          for x in _tasks(a.get('repo')) if _s(x.get('id')) == _s(a.get('id'))],
    'log': _log,
    'failure': _failure,
    'parseUrl': _parse_url,
    'status': _status,
    'config': _config,
})
