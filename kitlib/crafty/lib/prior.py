"""crafty prior: inspect prior work for a task within prior.lookbackDays.
Similar tasks, MRs, branches and commits tagged with the task, code hits of -Symbol, own docs and QA runs; the result is kept on the task.
Usage: crafty.py prior [-Task] <id> [-Repo <r>] [-Query <words>] [-Symbol <s>] [-Json]
Exit codes: 0 nothing that stops · 1 FOUND prior work · 2 usage.
Sections: L14-126 prior
"""
import datetime as dt, json, os.path as osp, re, sys
from concurrent.futures import ThreadPoolExecutor

from _kit import cli, config, host, jsonio, paths, proc, tracker
from _kit import params


# ---- prior: hits by kind (task, mr, branch, commit, code, doc, qa); FOUND ones stop the caller
def _git(d, *a):
    r = proc.git(d, *a, timeout=60)   # param-ok: hang bound
    return r.code, [x for x in (r.out or '').splitlines() if x]


NO_MRS = re.compile(r'(?i)(HTTP 404\b|\b404 [\w ]*not found|resources do not exist)|unknown git host|^no mr\.list$')   # group 1: the host has no such repo; else no host that lists MRs


@cli.aliases(task=['Item'])
def prior(task='', *, repo='', query='', symbol='', json_: bool = False):
    """Search recent tasks, MRs, branches, commits, symbols, docs, and QA runs for prior work on task."""
    if not task:
        print('usage: crafty.py prior -Task <id> [-Repo <r>] [-Query <words>] [-Symbol <s>] [-Json]')
        return 2
    kc = config.conf()
    tag = f'{kc.tracker_tag or ""}{task}'
    since = dt.datetime.now() - dt.timedelta(days=params.num('prior.lookbackDays'))
    claimed = [c for c in (((jsonio.read_state(paths.task_file(task)) or {}).get('prior') or {}).get('claimed') or []) if c]
    hits = []

    def add(kind, r, ref, title='', tagged=False, br=None, weak=''):
        hits.append({'kind': kind, 'repo': r, 'ref': ref, 'title': str(title or ''), 'tagged': bool(tagged),
                     'proj': host.host_project(r, raw=True).split('/')[-1] if r else None, 'branches': [b for b in (br or []) if b], 'weak': weak})
    id_rx = re.compile(re.escape(tag) + r'(?![A-Za-z0-9])', re.I)   # CU-12 is no hit for CU-123
    tt = (tracker.get_task(task) if tracker.is_task_id(task) else None) or {}   # an item id with no task: no lookup
    words = query or tt.get('name') or ''
    for d in tracker.similar_tasks(words, tt.get('list') or '', tt.get('parent') or '', (), (task,)) or []:
        wk = tracker.prior_weight(d, tt.get('assignees'))
        add('task', '', d.get('id'), f"{d.get('name')} (score {d.get('score')}{f'; {wk}' if wk else ''})", weak=wk)
    repos = [repo] if repo else (list(kc.tracker_repos or []) or [x.get('name') for x in (config.value('repos', []) or []) if isinstance(x, dict)])
    qs = [tag] + ([query] if query else [])

    def ask(rq, **k):
        return host.invoke('mr.list', {'repo': host.host_project(re.split(r'[\\/]', rq[0])[-1], raw=True), 'state': 'all', 'search': rq[1], 'updated_after': paths.kit_stamp('stored', since)}, **k)
    asks = [(r, q) for r in repos if r for q in qs]
    with ThreadPoolExecutor(8) as ex:   # one repo after another: 6 s for 4
        got = dict(zip(asks, ex.map(ask, asks)))
    for rq in [k for k, v in got.items() if v is None]:   # not read is not none: asked once more, alone (LAST_ERROR is its own); a repo the host does not have holds no MR
        if (v := ask(rq, no_memo=True)) is None and not (none := NO_MRS.search(host.LAST_ERROR or 'no mr.list')):
            cli.fail('Prior', f'the MRs of {rq[0]} were not read ({host.LAST_ERROR[:160]}): nothing stored; fix that or run it again')
        if v is None and not none[1]:
            print(f'prior: no MRs read for {rq[0]}: {host.LAST_ERROR or "the host has no mr.list command"}', file=sys.stderr)
        got[rq] = v or []
    for r in [x for x in repos if x]:
        n = re.split(r'[\\/]', r)[-1]
        tgt = host.repo_conf(n, 'target', 'main')
        merged_src = []   # merged into the target: a fix round, not a duplicate
        for q in qs:
            for m in got[(r, q)]:
                if m.get('state') == 'merged' and str(m.get('target_branch') or '') == tgt:
                    merged_src.append(str(m.get('source_branch') or ''))
                    continue
                txt = f"{m.get('title') or ''} {m.get('source_branch') or ''}"
                if m.get('iid') and m.get('state') != 'closed' and str(m.get('source_branch') or '') not in claimed and (q != tag or id_rx.search(txt)):
                    add('mr', n, f"{n}!{m['iid']} ({m.get('state')})", m.get('title'), bool(id_rx.search(txt)), [m.get('source_branch')])
        cands = [r, host.repo_conf(n, 'checkout', None), osp.join(kc.repos_root or '', n)]
        d = next((c for c in cands if c and osp.exists(osp.join(c, '.git'))), None)
        if not d:
            continue
        for b in _git(d, 'for-each-ref', '--format=%(refname:short)', 'refs/heads', 'refs/remotes')[1]:
            if id_rx.search(b) and re.sub(r'^origin/', '', b) not in claimed + merged_src:
                add('branch', n, b, '', True)
        nc = 0
        for c in _git(d, 'log', '--exclude=refs/kit/*', '--all', '-i', f'--grep={tag}', f'--since={since:%Y-%m-%d}', '--format=%h %s', '-n', '50')[1]:   # a commit on a claimed branch is this task's own
            if nc >= 5:
                break
            sha = c.split(' ')[0]
            if not id_rx.search(c) or _git(d, 'merge-base', '--is-ancestor', sha, f'origin/{tgt}')[0] == 0:
                continue
            on = [re.sub(r'^origin/', '', x) for x in _git(d, 'branch', '-a', '--format=%(refname:short)', '--contains', sha)[1]]
            if not [x for x in on if x in claimed + merged_src + [tgt]]:
                nc += 1
                add('commit', n, sha, c.split(' ', 1)[1] if ' ' in c else '', True, on)
        if symbol:
            for g in _git(d, 'grep', '-n', '-F', symbol, f"origin/{host.repo_conf(n, 'target', 'main')}", '--')[1][:3]:
                add('code', n, ':'.join(g.split(':', 3)[1:3]), '')
    st = jsonio.read_state(paths.task_file(task)) or {}
    for k, v in (st.get('docs') or {}).items():
        add('doc', '', k, (v or {}).get('url'))
    for e in [e for e in (st.get('envRuns') or []) if e]:
        add('qa', '', f"{e.get('env')} {e.get('at')}", e.get('result'))
    seen, uniq = set(), []
    for h in hits:
        if (k := f"{h['kind']} {h['ref']}") not in seen:
            seen.add(k)
            uniq.append(h)
    hits = uniq
    wave = bool(tt.get('parent')) and tt.get('parent') != '-'   # similar tasks: its wave siblings (checked at create)
    from crafty.lib import task_items
    grp = wave and task_items.is_group(tt['parent'])   # under a group only the same feature's tasks are the wave
    root = lambda i: task_items.feature_of(i) or i   # a feature and its area tasks are one wave

    def own(h):   # gate passed once: tagged branches are the same wave's
        return h['kind'] in ('doc', 'qa') or bool(h.get('weak')) or (wave and h['kind'] == 'task' and (not grp or root(str(h['ref'])) == root(task))) or (bool(claimed) and h['kind'] == 'branch' and bool(id_rx.search(str(h['ref']))))
    gate = [h for h in hits if not own(h)]

    def change(x):
        x['prior'] = {'at': paths.kit_stamp(), 'validUntil': paths.kit_stamp('stored', dt.datetime.now() + dt.timedelta(hours=params.num('prior.validHours'))),
                      'found': gate, 'claimed': claimed}
    jsonio.update_task_index(task, change)

    def paired(h):   # no -Repo: the task's own work across repos
        return not repo and h['tagged'] and bool(h['repo']) and h['kind'] != 'task'
    stop = [h for h in gate if not paired(h)]
    if json_:
        print(json.dumps({'task': task, 'found': hits}, indent=2, ensure_ascii=False))
    else:
        for h in hits:
            print(f"{'INFO' if own(h) or paired(h) else 'FOUND'} {h['kind']} {h['repo'] + ' ' if h['repo'] else ''}{h['ref']} {h['title']}")
        if not stop:
            print(f"NONE: no prior work for {task} (valid {params.param('prior.validHours')} h)")
    return 1 if stop else 0
