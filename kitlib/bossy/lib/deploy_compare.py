"""deploy_compare: bossy.py deploy compare (lib/deploy_compare.py): what differs between two branches, or what reached a deploy branch, in a date range.
Usage: deploy compare -Repo <name> -From <a> -To <b> [-Since <date|Nd|Nh>] [-Until <date>] [-Json] · deploy compare -Env <target>[,..] [-Since] [-Until] [-Days 14] [-Json].
Compare: commits in a not in b and b not in a (git --cherry-mark: a cherry-pick counts as present), each side's first-parent history (merge or commit, via a
fast-forward of the other), merged branches (source -> target counts). Env: repos[].deploys rows of the target: the deploy branch's pushes from its CI runs
(merge, fast-forward of its source, push, force-push; no runs: git dates) and every commit they brought, deploys done outside the kit included.
Each commit -> its MR (the message's ref, else mr.list merge / squash / head sha on any git host, else the merge that brought it) -> its tasks (track record,
else tracker.branchRx on MR title, source branch or commit subject) + tracker status. deploys.mark_in_test imports reached_mrs (intest -Env).
Outputs: counts + a people table; sidecar <runtime>/deploys/compare-<slug>.json (-Json: that JSON on stdout). Read-only on repos, host and tracker.
Exit codes: 0 ok · 1 a checkout, ref or git call failed · 2 usage.
Sections: L20-92 dates and git · L95-179 links · L182-281 compare and env · L284-401 report and verb"""
import datetime, json, os.path as osp, re, time
from concurrent.futures import ThreadPoolExecutor

from _kit import config, host, jsonio, paths, proc, tracker
from bossy.lib import util

UTC = datetime.timezone.utc


# ---- dates and git: range bounds, commit records, refs
FMT = '%m%x1f%H%x1f%P%x1f%an%x1f%cn%x1f%cI%x1f%s%x1f%b%x1e'
MR_MSG = (r'See merge request \S*?!(\d+)', r'^Merge pull request #(\d+)', r'^Merged PR (\d+)')   # GitLab, GitHub / Gitea, Azure merge texts
MR_SUBJ = r'\(#(\d+)\)\s*$'   # a GitHub squash subject
SRC_MSG = (r"^Merge branch '(?P<src>[^']+)'(?: of \S+)?(?: into '?(?P<dst>[^'\s]+)'?)?", r'^Merge pull request #\d+ from [^/\s]+/(?P<src>\S+)',
           r"^Merge remote-tracking branch '(?:origin/)?(?P<src>[^']+)'(?: into '?(?P<dst>[^'\s]+)'?)?")


def when(s, end=False):
    """-Since / -Until: 'YYYY-MM-DD' (a local day; end: its last second), an ISO time, or 'Nd' / 'Nh' back from now; '' -> None; bad text: ValueError."""
    s = str(s or '').strip()
    if not s:
        return None
    m = re.fullmatch(r'(\d+)([dh])', s)
    if m:
        return util.now() - datetime.timedelta(**{'days' if m[2] == 'd' else 'hours': int(m[1])})
    d = datetime.datetime.fromisoformat(s.replace('Z', '+00:00'))
    if end and re.fullmatch(r'\d{4}-\d\d-\d\d', s):
        d += datetime.timedelta(days=1, seconds=-1)
    return (d if d.tzinfo else d.astimezone()).astimezone(UTC)


def _at(v):
    try:
        d = datetime.datetime.fromisoformat(str(v or '').replace('Z', '+00:00'))
    except ValueError:
        return None
    return (d if d.tzinfo else d.astimezone()).astimezone(UTC)


def _in(c, since, until):
    t = _at(c['at'])
    return bool(t) and (not since or t >= since) and (not until or t <= until)


def _iso(t):
    return t.strftime('%Y-%m-%dT%H:%M:%SZ') if t else ''


def _local(v):
    t = _at(v)
    return t.astimezone().strftime('%Y-%m-%d %H:%M') if t else ''


def commits(repo, *rev):
    """git log <rev> as [{mark, sha, parents, author, by (committer), at, subject, body}]; a failed call raises RuntimeError."""
    r = util.git('log', f'--format={FMT}', *rev, cwd=repo)
    if r.code:
        raise RuntimeError(f"git log {' '.join(rev)} failed: {(r.err or r.out).strip()[:200]}")
    out = []
    for rec in r.out.split('\x1e'):
        f = rec.strip('\r\n').split('\x1f') + ['']   # the run's trimmed out drops the last record's empty body
        if len(f) >= 8:
            out.append({'mark': f[0], 'sha': f[1], 'parents': f[2].split(), 'author': f[3], 'by': f[4], 'at': f[5], 'subject': f[6], 'body': f[7].strip()})
    return out


def ref(repo, name):
    """origin/<name> when the remote has it, else <name> (a local branch, tag or sha); '' when neither resolves."""
    for c in (f'origin/{name}', name):
        if c and not util.git('rev-parse', '--verify', '-q', f'{c}^{{commit}}', cwd=repo).code:
            return c
    return ''


def _anc(repo, a, b):
    return not util.git('merge-base', '--is-ancestor', a, b, cwd=repo).code


def _fp_set(repo, r, since, until):
    a = [f'--since={_iso(since)}'] if since else []
    a += [f'--until={_iso(until)}'] if until else []
    return set(util.git('rev-list', '--first-parent', '--max-count=5000', *a, r, cwd=repo).out.split())


# ---- links: commit -> MR -> tasks + status
def _msg_mr(c):
    txt = f"{c['subject']}\n{c['body']}"
    n = next((m.group(1) for rx in MR_MSG for m in [re.search(rx, txt, re.M)] if m), None)
    if n or host.host_type() not in ('github', 'gitea'):   # '#n' elsewhere is an issue
        return n
    return next((m.group(1) for m in [re.search(MR_SUBJ, c['subject'])] if m), None)


def merge_source(c, mr=None):
    """(source, target) branch of a merge commit: its MR's, else the merge subject's; ('', '') when unknown."""
    if mr:
        return str(mr.get('source_branch') or ''), str(mr.get('target_branch') or '')
    m = next((m for rx in SRC_MSG for m in [re.search(rx, c['subject'])] if m), None)
    return (m.group('src'), (m.groupdict().get('dst') or '')) if m else ('', '')


def link_mrs(repo, rn, cs, deadline):
    """{sha: iid} and {iid: MR}: the message's ref, else mr.list merge / squash / head sha (every git host), else the merge that brought the commit."""
    by_sha = {c['sha']: c for c in cs}
    of = {c['sha']: n for c in cs for n in [_msg_mr(c)] if n}
    det, p = {}, host.host_project(rn, raw=True)
    ats = [t for t in (_at(c['at']) for c in cs) if t]
    after = _iso(min(ats) - datetime.timedelta(days=1)) if ats else ''
    for pg in range(1, 6):
        if not cs or time.time() > deadline:
            break
        try:
            page = [x for x in (host.invoke('mr.list', {'repo': p, 'state': 'merged', 'updated_after': after, 'order_by': 'updated_at', 'per_page': 100, 'page': pg}) or []) if isinstance(x, dict)]
        except Exception:
            page = []
        new = [x for x in page if str(x.get('iid')) not in det]   # hosts without paging return page 1 again
        for x in page:
            det[str(x.get('iid'))] = x
            for k in ('merge_commit_sha', 'squash_commit_sha', 'sha'):
                if x.get(k) in by_sha:
                    of.setdefault(x[k], str(x.get('iid')))
        if len(page) < 100 or not new or all(s in of for s in by_sha):
            break
    for c in sorted((c for c in cs if len(c['parents']) > 1 and c['sha'] in of), key=lambda c: _at(c['at']) or datetime.datetime.min.replace(tzinfo=UTC)):
        if time.time() > deadline:
            break
        for s in util.git('rev-list', f"{c['sha']}^2", f"^{c['parents'][0]}", cwd=repo).out.split():   # oldest merge first: an inner merge keeps its commits
            if s in by_sha:
                of.setdefault(s, of[c['sha']])
    for n in sorted(set(of.values()) - set(det))[:40]:
        if time.time() > deadline:
            break
        try:
            x = host.invoke('mr.get', {'repo': p, 'n': n})
        except Exception:
            x = None
        if isinstance(x, dict) and x.get('iid'):
            det[n] = x
    return of, det


def _who(v):
    return str((v.get('username') or v.get('name') or '') if isinstance(v, dict) else (v or ''))


def link_tasks(rn, of, det, cs, deadline, statuses=True):
    """{iid: [task ids]}, {sha: [task ids]} for commits without an MR, {task: status} (statuses off: {}): track records first, else tracker.branchRx."""
    from bossy.lib import deploys
    rev = {}
    for tid, t in ((jsonio.read_tracking() or {}).get('tasks') or {}).items():
        for m in ((t or {}).get('mrs') or []) + ((t or {}).get('routedMrs') or []):
            rev.setdefault(deploys.canon_mr(util.mr_ref(m)), []).append(tid)
    rx = tracker.task_tag_rx()

    def tags(txt):
        return config.uniq([m.group('id') for m in re.finditer(rx, txt)]) if rx else []
    by_mr = {n: config.uniq(rev.get(f'{rn}!{n}') or tags(f"{(det.get(n) or {}).get('title', '')} {(det.get(n) or {}).get('source_branch', '')}")) for n in set(of.values())}
    by_c = {c['sha']: tags(c['subject']) for c in cs if c['sha'] not in of}
    def status(tid):
        if time.time() > deadline:
            return '(not read: time)'
        try:
            return str((tracker.get_task(tid) or {}).get('status') or '?')
        except Exception as e:
            return f'(unreadable: {str(e)[:60]})'
    ids = config.uniq([t for v in list(by_mr.values()) + list(by_c.values()) for t in v]) if statuses else []
    with ThreadPoolExecutor(max_workers=6) as pool:   # one tracker read per task, 6 at a time
        st = dict(zip(ids, pool.map(status, ids)))
    return by_mr, {k: v for k, v in by_c.items() if v}, st


# ---- compare and env: one repo's facts
def _row(c, of, by_c):
    return {'sha': c['sha'][:8], 'at': c['at'], 'author': c['author'], 'by': c['by'], 'subject': c['subject'][:100], 'mr': of.get(c['sha'], ''),
            'merge': len(c['parents']) > 1, 'tasks': by_c.get(c['sha'], [])}


def _finish(rep, repo, rn, cs, deadline, walked, statuses=True):
    """MRs, tasks, flows and rows for every commit the report names; walked: {sha: branch it was read on} (a merge's default target)."""
    uniq = list({c['sha']: c for c in cs}.values())
    of, det = link_mrs(repo, rn, uniq, deadline)
    by_mr, by_c, st = link_tasks(rn, of, det, uniq, deadline, statuses)
    flows = {}
    for c in uniq:
        if len(c['parents']) > 1:
            src, dst = merge_source(c, det.get(of.get(c['sha'], '')))
            k = f"{src or '?'} -> {dst or walked.get(c['sha'], '?')}"
            flows[k] = flows.get(k, 0) + 1
    mrs = []
    for n in sorted(set(of.values()), key=lambda n: int(n) if n.isdigit() else 0):
        x = det.get(n) or {}
        mrs.append({'ref': f'{rn}!{n}', 'title': str(x.get('title') or '')[:100], 'source': x.get('source_branch') or '', 'target': x.get('target_branch') or '',
                    'author': _who(x.get('author')), 'mergedBy': _who(x.get('merged_by')), 'mergedAt': x.get('merged_at') or '', 'url': x.get('web_url') or '',
                    'commits': len([s for s, v in of.items() if v == n]), 'tasks': by_mr.get(n, [])})
    rep.update(flows=flows, mrs=mrs, tasks=st, noMr=len([c for c in uniq if c['sha'] not in of]))
    return of, by_c


def compare_repo(rp, a, b, since, until, deadline):
    """-From a -To b: each side's own commits (cherry-picks present), first-parent history in range, merges, MRs, tasks."""
    d, rn = str(rp.get('checkout') or ''), str(rp.get('name') or '')
    host.git_fetch(d, refs=[a, b])
    ra, rb = ref(d, a), ref(d, b)
    if not ra or not rb:
        raise RuntimeError(f"{rn}: ref {a if not ra else b} not found in {d} (fetched origin)")
    rep, cs, walked = {'repo': rn, 'mode': 'compare', 'a': a, 'b': b, 'since': _iso(since), 'until': _iso(until), 'only': {}, 'cherryPicked': {}, 'history': {}}, [], {}
    for side, flag in ((a, '--left-only'), (b, '--right-only')):
        got = [c for c in commits(d, flag, '--cherry-mark', f'{ra}...{rb}') if _in(c, since, until)]
        rep['cherryPicked'][side] = len([c for c in got if c['mark'] == '='])
        rep['only'][side] = [c for c in got if c['mark'] != '=']
        cs += rep['only'][side]
    for side, r, other in ((a, ra, rb), (b, rb, ra)):
        rng = ([f'--since={_iso(since)}'] if since else []) + ([f'--until={_iso(until)}'] if until else [])
        fp, fo = commits(d, '--first-parent', '--max-count=500', *rng, r), _fp_set(d, other, since, until)
        rep['history'][side] = [dict(c, via='both' if c['sha'] in fo else '') for c in fp]   # on both first-parent lines: branched from or fast-forwarded, git cannot tell
        walked.update({c['sha']: side for c in fp})
        cs += fp
    of, by_c = _finish(rep, d, rn, cs, deadline, walked)
    own = {x: {of.get(c['sha']) for c in rep['only'][x]} for x in (a, b)}
    for m in rep['mrs']:   # an MR with commits on one side only: that side; else in both
        n = m['ref'].rsplit('!', 1)[1]
        m['side'] = f'{a} only' if n in own[a] and n not in own[b] else f'{b} only' if n in own[b] and n not in own[a] else 'both'
    rep['mrs'].sort(key=lambda m: m['side'] == 'both')
    for side in (a, b):
        rep['only'][side] = [_row(c, of, by_c) for c in rep['only'][side]]
        rep['history'][side] = [dict(_row(c, of, by_c), via=c['via']) for c in rep['history'][side]]
    return rep


def env_repo(rp, dep, since, until, deadline, statuses=True):
    """A deploy row's branch: pushes in range from its CI runs (else git dates), the commits they brought, their MRs and tasks."""
    d, rn, br = str(rp.get('checkout') or ''), str(rp.get('name') or ''), str(dep.get('branch'))
    src = next(iter(config.split_list(dep.get('from') or [])), '') or str(rp.get('target') or 'main')
    host.git_fetch(d, refs=[br, src])
    rbr, rsrc = ref(d, br), ref(d, src)
    if not rbr:
        raise RuntimeError(f'{rn}: deploy branch {br} not found in {d}')
    try:
        runs = [x for x in (host.invoke('ci.runs', {'repo': host.host_project(rn, raw=True), 'ref': br, 'per_page': 100}) or []) if isinstance(x, dict) and x.get('sha')]
    except Exception:
        runs = []
    have = {ln.split(' ')[0] for ln in proc.git(d, 'cat-file', '--batch-check', input='\n'.join(str(x['sha']) for x in runs) + '\n').out.splitlines() if ' commit ' in ln}
    ev = sorted(((t, str(x['sha'])) for x in runs for t in [_at(x.get('created_at'))] if t and str(x['sha']) in have), key=lambda e: e[0])
    before = [e for e in ev if since and e[0] < since]
    inr = [e for e in ev if (not since or e[0] >= since) and (not until or e[0] <= until)]

    def fp_before(t):
        return util.git('rev-list', '-1', '--first-parent', f'--before={_iso(t)}', rbr, cwd=d).out.strip()
    rl = util.git('rev-parse', '--verify', '-q', f'{rbr}@{{{_iso(since)}}}', cwd=d) if since and not before and rbr.startswith('origin/') else None
    logged = rl.out.strip() if rl and not rl.code and 'only goes back' not in (rl.err or '') else ''   # the fetched ref's reflog: its head at -Since
    source = 'ci runs' if before else 'reflog' if logged else 'git dates (a reset or force-push in range is not visible: no CI run or reflog before -Since)'
    base = before[-1][1] if before else logged or (fp_before(since) if since else '')
    head = rbr if not until or until >= util.now() else (inr[-1][1] if inr else fp_before(until))
    pushes, prev = [], base
    for t, s in inr:
        if s == prev:
            continue
        c = (commits(d, '-1', s) or [{}])[0]
        on_src = bool(rsrc) and _anc(d, s, rsrc)
        kind = ('push' if not prev else ('reset' if on_src else 'force-push') if not _anc(d, prev, s) else 'merge' if len(c.get('parents') or []) > 1 and c['parents'][0] == prev
                else 'fast-forward' if on_src else 'push')
        n = len(util.git('rev-list', s, *([f'^{prev}'] if prev else ['--max-count=500']), cwd=d).out.split())
        pushes.append({'at': _iso(t), 'sha': s[:8], 'kind': kind, 'from': src if kind in ('fast-forward', 'reset') else merge_source(c)[0] if kind == 'merge' else '',
                       'commits': n, 'by': c.get('by', '')})
        prev = s
    reached = commits(d, '--max-count=2000', head, f'^{base}') if base else commits(d, '--max-count=500', *([f'--since={_iso(since)}'] if since else []), head)
    rep = {'repo': rn, 'mode': 'env', 'env': dep.get('target'), 'branch': br, 'source': source, 'from': src, 'since': _iso(since), 'until': _iso(until),
           'base': base[:8], 'head': (util.git('rev-parse', head, cwd=d).out.strip() or head)[:8], 'pushes': pushes}
    of, by_c = _finish(rep, d, rn, reached, deadline, {c['sha']: br for c in reached}, statuses)
    rep['reached'] = [_row(c, of, by_c) for c in reached]
    return rep


# ---- report and verb: tables, sidecar, intest feed
def _repos():
    return [r for r in (config.value('repos', []) or []) if isinstance(r, dict)]


def env_rows(envs):
    """[(repo, deploy row)] of the targets with a branch and a checkout on disk (phones, tags, ssh-only rows without a branch: none)."""
    return [(r, x) for r in _repos() for x in (r.get('deploys') or []) if isinstance(x, dict) and x.get('target') in envs and x.get('branch')
            and not x.get('laneApk') and r.get('checkout') and osp.isdir(str(r['checkout']))]


def reached_mrs(envs, since, until=None, budget_sec=None):
    """deploy intest -Env: {'<repo>!<iid>': [task ids]} of every MR that reached the targets' branches in range (deploys outside the kit) + one line per repo."""
    out, lines, end = {}, [], time.time() + (budget_sec or util.fparam('deploy.planTimeoutSec'))
    for rp, dep in env_rows(envs):
        try:
            rep = env_repo(rp, dep, since, until, end, statuses=False)   # intest reads each task's status itself
        except Exception as e:
            lines.append(f"REACH {rp.get('name')} {dep.get('branch')}: not read ({str(e)[:120]})")
            continue
        for m in rep['mrs']:
            out[m['ref']] = m['tasks']
        lines.append(f"REACH {rep['repo']} {rep['branch']} since {rep['since'][:16]} ({rep['source']}): {len(rep['pushes'])} push(es), "
                     f"{len(rep['reached'])} commit(s), {len(rep['mrs'])} MR(s)")
    return out, lines


def _people(rep):
    """Table rows for people: one per MR, then commits with no MR (merge commits skipped)."""
    st = rep.get('tasks') or {}
    rows = [f"| {m.get('side', 'reached')} | {_local(m['mergedAt'])} | {m['ref']} | {m['source'] or '?'} -> {m['target'] or '?'} | {m['mergedBy'] or m['author']} | "
            f"{', '.join(f'{t} ({st.get(t, chr(63))})' for t in m['tasks']) or '-'} | {m['title'][:60]} |" for m in rep['mrs']]
    lone = [c for k in ('only', 'history') for v in (rep.get(k) or {}).values() for c in v] + (rep.get('reached') or [])
    seen = set()
    for c in lone:
        if not c['mr'] and not c['merge'] and c['sha'] not in seen:
            seen.add(c['sha'])
            rows.append(f"| no MR | {_local(c['at'])} | {c['sha']} | commit | {c['by']} | {', '.join(f'{t} ({st.get(t, chr(63))})' for t in c['tasks']) or '-'} | {c['subject'][:60]} |")
    return rows


def _text(rep):
    st = rep.get('tasks') or {}
    counts = {}
    for v in st.values():
        counts[v] = counts.get(v, 0) + 1
    rng = f"{_local(rep['since']) or 'start'}..{_local(rep['until']) or 'now'}"
    if rep['mode'] == 'compare':
        a, b = rep['a'], rep['b']
        yield f"compare {rep['repo']} {a} vs {b}, {rng} local (commit dates)"
        for x, y in ((a, b), (b, a)):
            h = rep['history'][x]
            yield (f"  {x} not in {y}: {len(rep['only'][x])} commit(s), {rep['cherryPicked'][x]} cherry-picked (in both) · first-parent {len(h)}: "
                   f"{len([c for c in h if c['merge']])} merge(s), {len([c for c in h if c['via']])} shared with {y}")
    else:
        yield f"env {rep['env']}: {rep['repo']} {rep['branch']} {rng} ({rep['source']}), base {rep['base'] or '-'} -> head {rep['head']}"
        for p in rep['pushes']:
            how = f"{p['kind']} to {p['from']}" if p['kind'] in ('reset', 'fast-forward') else f"{p['kind']} of {p['from']}" if p['from'] else p['kind']
            yield f"  push {_local(p['at'])} {how} -> {p['sha']}, {p['commits']} commit(s), head committed by {p['by'] or '?'}"
        yield f"  reached: {len(rep['reached'])} commit(s)"
    if rep['flows']:
        tgt = {}
        for k, v in rep['flows'].items():
            tgt[k.split(' -> ')[-1]] = tgt.get(k.split(' -> ')[-1], 0) + v
        yield '  merges into: ' + ' · '.join(f'{k} {v}' for k, v in sorted(tgt.items(), key=lambda kv: -kv[1]))
        busy = max(tgt, key=tgt.get)
        other = [(k, v) for k, v in rep['flows'].items() if k.split(' -> ')[-1] != busy or k.split(' -> ')[0] in tgt]
        if other:   # merges outside the busiest line's feature merges (deploys, back-merges, hotfixes); those: the table
            yield '  branch merges: ' + ' · '.join(f'{k} {v}' for k, v in sorted(other, key=lambda kv: -kv[1])[:10])
    yield f"  MRs {len(rep['mrs'])} · no MR {rep['noMr']} commit(s) · tasks {len(st)}{' (' + ', '.join(f'{k} {v}' for k, v in counts.items()) + ')' if counts else ''}"
    rows = _people(rep)
    if rows:
        yield '| side | merged (local) | MR / sha | source -> target | by | tasks (status) | title |'
        yield '|---|---|---|---|---|---|---|'
        yield from rows[:40]
        if len(rows) > 40:
            yield f'  +{len(rows) - 40} more row(s) in the sidecar'


def compare(repo=(), a='', b='', envs=(), since='', until='', days=14, json_=False):
    """The verb: -Repo -From -To, or -Env; prints counts + the people table and writes the sidecar."""
    try:
        s, u = when(since), when(until, end=True)
    except ValueError as e:
        print(f'usage: deploy compare: bad -Since / -Until ({e}): YYYY-MM-DD, an ISO time or Nd / Nh')
        return 2
    if not envs and not (repo and a and b):
        print('usage: deploy compare -Repo <name> -From <a> -To <b> [-Since <date|Nd>] [-Until <date>] [-Json] · deploy compare -Env <target>[,..] [-Since] [-Until] [-Days 14] [-Json]')
        return 2
    end, reps = time.time() + util.fparam('deploy.planTimeoutSec'), []
    try:
        if envs:
            rows = env_rows(envs)
            if not rows:
                print(f"deploy compare: no repos[].deploys row of {', '.join(envs)} has a branch and a checkout on disk")
                return 1
            reps = [env_repo(rp, dep, s or util.now() - datetime.timedelta(days=days), u, end) for rp, dep in rows]
        else:
            for name in repo:
                rp = next((r for r in _repos() if name in [r.get('name')] + list(r.get('aliases') or [])), None)
                if not rp or not osp.isdir(str(rp.get('checkout') or '')):
                    print(f'deploy compare: repo {name} has no checkout on disk (repos[].checkout)')
                    return 1
                reps.append(compare_repo(rp, a, b, s, u, end))
    except RuntimeError as e:
        print(f'deploy compare: {e}')
        return 1
    f = osp.join(paths.kit_path('deploys', create=True), f"compare-{paths.slug('-'.join(envs) if envs else '-'.join(list(repo) + [a, b]))}.json")
    body = json.dumps({'at': paths.kit_stamp(), 'reports': reps}, indent=1, ensure_ascii=False)
    jsonio.write_atomic(f, body)
    if json_:
        print(body)
        return 0
    for rep in reps:
        for ln in _text(rep):
            print(ln)
    print(f'sidecar: {f}')
    return 0
