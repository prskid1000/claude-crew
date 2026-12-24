"""bitbucket: Bitbucket Cloud git host + Bitbucket Pipelines CI (port of kitlib/_kit/vendors/host_bitbucket.py): REST 2.0, env
BITBUCKET_TOKEN ('user:app-password' = basic, else bearer); no native merge-when-green (the kit's automerge list).
Registers git-host/bitbucket, ci/bitbucket at import.
Sections: L14-140 git-host · L143-222 ci
Usage: import _kit.vendors.host_bitbucket (no CLI). Exit codes: none (library)."""
import re

from .. import adapters, host
from ..clock import now
from ..config import dig as _g
from ..host import _list, _s, enc


# ---- git-host: pull requests, repos, branch restrictions

def bb(path, method='GET', body=None, probe=False, log=False):
    """__Bb: a Bitbucket REST call."""
    return host.rest('https://api.bitbucket.org/2.0', 'BITBUCKET_TOKEN', 'auto', method, path, body, probe, log)


def kit_auto(repo, n, drop=False, sha=''):
    """__KitAuto: the kit's own merge-when-green list (tracking automerge), with the head it was set for."""
    from ..jsonio import update_tracking

    def ch(t):
        if drop:
            t['automerge'].pop(f'{repo}!{n}', None)
        else:
            t['automerge'][f'{repo}!{n}'] = {**(o if isinstance(o := t['automerge'].get(f'{repo}!{n}'), dict) else {}), 'at': now(naive=True).strftime('%Y-%m-%dT%H:%M:%S'), 'sha': sha}
    update_tracking(ch)


def bb_mr(p):
    """__BbMr: a pull request -> mr_obj; None without an id."""
    if not isinstance(p, dict) or not p.get('id'):
        return None
    st = {'OPEN': 'opened', 'MERGED': 'merged'}.get(p.get('state'), 'closed')
    return host.mr_obj({'iid': p['id'], 'title': p.get('title'), 'state': st, 'source_branch': _g(p, 'source', 'branch', 'name'),
                        'target_branch': _g(p, 'destination', 'branch', 'name'), 'sha': _g(p, 'source', 'commit', 'hash'), 'merge_commit_sha': _g(p, 'merge_commit', 'hash'),
                        'merged_at': p.get('updated_on') if p.get('state') == 'MERGED' else None, 'updated_at': p.get('updated_on'), 'draft': bool(p.get('draft')),
                        'web_url': _g(p, 'links', 'html', 'href'), 'author': _s(_g(p, 'author', 'nickname')), 'description': _s(p.get('description'))})


def _pr(a, tail=''):
    return f"repositories/{a.get('repo')}/pullrequests/{a.get('n')}{tail}"


def _bq(x):
    """A BBQL string value: backslash and double quote escaped."""
    return _s(x).replace('\\', '\\\\').replace('"', '\\"')


def _mr_list(a, v):
    st = {'opened': ['OPEN'], 'merged': ['MERGED'], 'closed': ['DECLINED', 'SUPERSEDED']}.get(_s(a.get('state'))) or ['OPEN', 'MERGED', 'DECLINED']
    q = []
    if a.get('source_branch'):
        q.append(f'source.branch.name="{_bq(a["source_branch"])}"')
    if a.get('target_branch'):
        q.append(f'destination.branch.name="{_bq(a["target_branch"])}"')
    if a.get('search'):   # searchIn title,source_branch: the branch name matches too
        sq = f'title~"{_bq(a["search"])}"'
        q.append(f'({sq} OR source.branch.name~"{_bq(a["search"])}")' if 'source_branch' in _s(a.get('searchIn')) else sq)
    if a.get('updated_after'):
        q.append(f"updated_on>{a['updated_after']}")
    p = bb(f"repositories/{a.get('repo')}/pullrequests?pagelen=50{''.join(f'&state={s}' for s in st)}{('&q=' + enc(' AND '.join(q))) if q else ''}")
    return [m for m in (bb_mr(x) for x in host.mr_rows(p, 'values')) if m and (not a.get('author_username') or m.get('author') == a['author_username'])]


def _merge(a, v):
    sha = (bb_mr(bb(_pr(a))) or {}).get('sha')
    if a.get('sha') and sha != a['sha']:   # the merge call takes no commit
        host._fail(f"bitbucket merge {a.get('n')}: its head is {sha or 'unknown'}, not {a['sha']}")
        return None
    if a.get('auto'):
        if (host.invoke('ci.status', {'repo': a.get('repo'), 'sha': sha}, no_memo=True) or {}).get('status') != 'success':
            kit_auto(a.get('repo'), a.get('n'), sha=sha)
            m = bb_mr(bb(_pr(a)))
            if m:
                m['auto_merge'] = 'kit'
            return m
    strat = {'merge': 'merge_commit', 'rebase': 'fast_forward'}.get(_s(a.get('method')), 'squash')
    return bb_mr(bb(_pr(a, '/merge'), 'POST', {'merge_strategy': strat, 'close_source_branch': host.delete_branch(a)}))


def _changes(a, v):
    vals = host.mr_rows(bb(_pr(a, '/diffstat?pagelen=100')), 'values')
    return host.changed([{'new_path': _g(x, 'new', 'path') if x.get('new') else _g(x, 'old', 'path'),
                         'old_path': _g(x, 'old', 'path') if x.get('old') else _g(x, 'new', 'path')} for x in vals])


def _compare(a, v):
    c = bb(f"repositories/{a.get('repo')}/diffstat/{enc(a.get('to'))}..{enc(a.get('from'))}?pagelen=100")
    if not c:
        return None
    return host.compared([host.diff_file(_s(_g(x, 'new', 'path')) + ('' if x.get('new') else _s(_g(x, 'old', 'path'))),
                                     _s(_g(x, 'old', 'path')) + ('' if x.get('old') else _s(_g(x, 'new', 'path')))) for x in host.mr_rows(c, 'values')], more=bool(c.get('next')))


def _protect(a, v):
    """branch.protect: branch restrictions force + delete (pushes stay open); ok | set | skip | failed; never loosens one."""
    rp = f"repositories/{a.get('repo')}/branch-restrictions"
    r = bb(f"{rp}?pattern={enc(a.get('branch'))}&pagelen=100")
    if r is None:
        return host.protect_fail(a.get('repo'))
    have = [x.get('kind') for x in _list(r.get('values')) if x.get('pattern') == a.get('branch')]
    miss = [k for k in ('force', 'delete') if k not in have]
    if not miss:
        return 'ok'
    for kd in miss:
        if bb(rp, 'POST', {'kind': kd, 'pattern': a.get('branch'), 'branch_match_kind': 'glob'}) is None:
            return host.protect_fail(a.get('repo'))
    return 'set'


def _whoami(a, v):
    u = bb('user') or {}
    return _s(u.get('username') or u.get('nickname'))


adapters.register('git-host', 'bitbucket', {
    'mr.get': lambda a, v: bb_mr(bb(_pr(a))),
    'mr.list': _mr_list,
    'mr.update': lambda a, v: bb_mr(bb(_pr(a), 'PUT', {'title': a.get('title'), 'description': a.get('body')})),
    'mr.changes': _changes,
    'mr.create': lambda a, v: bb_mr(bb(f"repositories/{a.get('repo')}/pullrequests", 'POST', {'title': a.get('title'), 'description': a.get('body'),
                                                                                             'source': {'branch': {'name': a.get('source')}},
                                                                                             'destination': {'branch': {'name': a.get('target')}},
                                                                                             'close_source_branch': host.delete_branch(a)})),
    'mr.note': lambda a, v: {'note': (bb(_pr(a, '/comments'), 'POST', {'content': {'raw': a.get('body')}}) or {}).get('id')},
    'mr.merge': _merge,
    'mr.unauto': lambda a, v: (kit_auto(a.get('repo'), a.get('n'), drop=True), bb_mr(bb(_pr(a))))[1],
    'mr.url': lambda a, v: f"https://bitbucket.org/{a.get('repo')}/pull-requests/{a.get('n')}",
    # markup references: "pull request #7" in a['repo'] (#7 alone = an issue); URLs, ws/repo#7: core
    'mr.parseRef': lambda a, v: host.short_ref(a, r'^pull request #(?P<n>\d+)$', 'bitbucket'),
    'whoami': _whoami,
    'repo.base': lambda a, v: host.commit_obj((bb(f"repositories/{a.get('repo')}/merge-base/{enc(a.get('a'))}..{enc(a.get('b'))}") or {}).get('hash')),
    'repo.commit': lambda a, v: (lambda c: host.commit_obj(c.get('hash'), c.get('date')))(bb(f"repositories/{a.get('repo')}/commit/{enc(a.get('ref'))}") or {}),
    'repo.compare': _compare,
    'branch.protect': _protect,
})


# ---- ci: Bitbucket Pipelines (job id = <pipeline uuid>/<step uuid>)
def bb_run(p):
    """__BbRun: a pipeline (or step) -> ci_run."""
    if _g(p, 'state', 'result', 'name'):
        st = host.ci_word(_g(p, 'state', 'result', 'name'))
    elif _g(p, 'state', 'stage', 'name') == 'PAUSED':
        st = 'manual'
    else:
        st = host.ci_word(_g(p, 'state', 'name'))
    return host.ci_run(p.get('uuid'), _g(p, 'target', 'commit', 'hash'), st, p.get('created_on'), p.get('completed_on') or p.get('created_on'))


def _pid(repo, p):
    """A pipeline id as the API takes it: a build number (ci.status) -> its uuid."""
    return _run_uuid(repo, p) if _s(p).isdigit() else _s(p)


def _steps(a):
    return [x for x in host.mr_rows(bb(f"repositories/{a.get('repo')}/pipelines/{enc(_pid(a.get('repo'), a.get('id')))}/steps?pagelen=100"), 'values') if x]


def _runs(a, v):
    p = bb(f"repositories/{a.get('repo')}/pipelines?target.branch={enc(a.get('ref'))}&sort=-created_on&pagelen={a.get('per_page') or 20}")
    sha = _s(a.get('sha'))
    return [r for r in (bb_run(x) for x in host.mr_rows(p, 'values') if x) if not sha or _s(r.get('sha')).startswith(sha[:12])]


def _log(a, v):
    p, _, s = _s(a.get('id')).partition('/')
    return bb(f"repositories/{a.get('repo')}/pipelines/{enc(_pid(a.get('repo'), p))}/steps/{enc(s)}/log", log=True)


def _failure(a, v):
    """The step's own result: FAILED = script, ERROR = infra (a Pipelines error)."""
    s = next((x for x in _steps(a) if _s(_g(x, 'state', 'result', 'name')) in ('FAILED', 'ERROR')), None)
    if not s:
        return None
    rn = _g(s, 'state', 'result', 'name')
    f = host.ci_failure(a, {'id': f"{a.get('id')}/{s.get('uuid')}", 'name': s.get('name'), 'failure_reason': _s(rn), 'reason': 'infra' if rn == 'ERROR' else 'script'})
    em = _g(s, 'state', 'result', 'error', 'message')
    if f and em:
        f['excerpt'] = f"{em}\n{f['excerpt']}".strip()
    return f


def _run_uuid(repo, n):
    """A pipeline build number -> its uuid (jobs and log need it); not found: the number."""
    pl = next((x for x in host.mr_rows(bb(f"repositories/{repo}/pipelines?sort=-created_on&pagelen=100"), 'values') if _s(x.get('build_number')) == _s(n)), None)
    return _s(pl['uuid']) if pl and pl.get('uuid') else _s(n)


def _parse_url(a, v):
    m = re.search(r'(?P<url>https?://[^\s)\]]+?/(?P<repo>[^/\s]+/[^/\s]+)/pipelines/results/(?P<n>\d+)(?:/steps/(?:%7B|\{)?(?P<s>[0-9a-fA-F-]{36})(?:%7D|\})?)?)', _s(a.get('text')))
    if not m:
        return {}
    run = _run_uuid(m['repo'], m['n'])
    return {'url': m['url'], 'run': run, 'job': f"{run}/{{{m['s']}}}" if m['s'] else ''}


def _status(a, v):
    if not a.get('sha'):
        return None
    vals = [x for x in host.mr_rows(bb(f"repositories/{a.get('repo')}/commit/{a['sha']}/statuses?pagelen=100"), 'values', whole=True) if x]
    st = host.ci_roll([host.ci_word(x.get('state')) for x in vals])
    if not st:
        return None
    ids = [m.group(1) for m in (re.search(r'/pipelines/results/(\d+)', _s(x.get('url'))) for x in vals) if m]
    return host.ci_stat(ids[0] if ids else None, st)   # a build number: _steps / _log map it to the uuid


adapters.register('ci', 'bitbucket', {
    'runs': _runs,
    'jobs': lambda a, v: [host.ci_job(f"{a.get('id')}/{x.get('uuid')}", x.get('name'), bb_run(x)['status'], x.get('completed_on'),
                                      {'ERROR': 'infra', 'FAILED': 'script'}.get(_s(_g(x, 'state', 'result', 'name')), '')) for x in _steps(a)],
    'log': _log,
    'failure': _failure,
    'parseUrl': _parse_url,
    'status': _status,
    'config': lambda a, v: bb(f"repositories/{a.get('repo')}/src/{enc(a.get('ref'))}/bitbucket-pipelines.yml", probe=True),
})
