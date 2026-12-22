"""deploys: the deploy batch of bossy E5 (lib/deploys.py). Verb `deploy` (bossy.py VERBS):
  deploy plan [-Env t] [-Json] [-Offline <fixture>] [-TimeoutSec n] · request -Mrs <refs> -Run <run> [-Note] [-Json] [-Quiet] · record -Env <t,..>
  [-Mrs] [-By] [-Note] · intest [-Apply] [-Quiet] [-Tasks | -Mrs | -Env [-Since]] [-Days 14] (-Env: + MRs that reached the env branches, deploy_compare.py) ·
  compare -Repo -From -To | -Env [-Since] [-Until] [-Json] (deploy_compare.py) · merge · pick -Repo -To -Mrs (one fix onto a deploy branch; deploy_merge.py) · run -To t [-Repo] [-Mrs]
  [-Decision -Agent] · schedule / watch (deploy_schedule.py) · restart -Env <t,..> [-Service] [-WaitMinutes 20] [-RecheckSeconds 120] [-Ungated] [-Agent].
supervise_flags_deploys (hooks.py): a done task live on a test env -> inTest (due tasks by name; LIVE NOT IN TEST ACT); the plan cached (DEPLOY ASK / GO / RETRY, held / waiting lines).
deploy_restart_ssh: the ssh kind's restart (pokey deployed.py imports it). Deploy kinds and paths: pokey.lib.deployed (one registry).
Exit codes: 0 ok · 1 failed / unknown (restart) / REFUSED · 2 usage · 3 restart not run: the host stayed busy.
Sections: L21-310 helpers · L313-747 intest · L750-842 deploy · L845-1258 plan · L1261-1326 run · L1329-1423 restart ·
  L1426-1878 supervise"""
import base64, contextlib, datetime, glob, json, os, re, subprocess, sys, threading, time
import os.path as osp

from _kit import adapters, cli, config, host, jsonio, locks, log, markdown, params, paths, proc, tracker
from _kit.config import uniq as _uniq
from bossy.lib import util

UTC = datetime.timezone.utc


# ---- helpers: fixtures, MR refs, deploy targets, child probes
def _mem(o, k):
    """Case-insensitive dict attribute lookup, returning None when absent."""
    if not isinstance(o, dict) or k is None:
        return None
    if k in o:
        return o[k]
    lk = str(k).lower()
    return next((v for kk, v in o.items() if str(kk).lower() == lk), None)


def _ls(v):
    return [x for x in (v if isinstance(v, list) else [v]) if x not in (None, '')] if v is not None else []


def _repos():
    return [r for r in (config.value('repos', []) or []) if isinstance(r, dict)]


def _hhmm_s(t):
    return t.astimezone().strftime('%Y-%m-%dT%H:%M:%S') if t else None


def no_test_rx(lanes=False, intest=False):
    """Get-NoTestRx: targets that are not test envs (deploys[].production, else deploy.productionPattern); lanes: + laneApk;
    intest: an intest_targets() production target stays in (deploy intest probes it)."""
    rx = str(config.setting('deploy.productionPattern', '') or '')
    n, rows = [], [d for r in _repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target')]
    keep = intest_targets() if intest else set()
    for d in rows:
        t = d['target']
        prod = d.get('production') if d.get('production') is not None else bool(rx and re.search(rx, t, re.I))
        if (prod and t not in keep) or (lanes and d.get('laneApk')):
            n.append(re.escape(t))
    return f"^({'|'.join(n)})$"


def intest_targets():
    """Targets with deploys[].inTest on a row (e.g. a critical env testers check, production or not): an MR live there is enough for inTest."""
    return {d['target'] for r in _repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target') and d.get('inTest')}


def deploy_targets():
    """[(target, repo, production)] of repos[].deploys (laneApk phones skipped): the names a deploy word is recorded against."""
    prod = no_test_rx()
    return [(d['target'], str(r.get('name') or ''), bool(re.search(prod, d['target'], re.I))) for r in _repos() for d in _ls(r.get('deploys'))
            if isinstance(d, dict) and d.get('target') and not d.get('laneApk')]


def _nt(t, lanes=False):
    return bool(re.search(no_test_rx(lanes), str(t or ''), re.I))


def qa_run_start(run):
    """Read QA run start timestamp from run.json (or legacy dated run folder name), else None."""
    if not re.match(r'^\d{4}-', run or ''):
        st = (jsonio.read_json(osp.join(paths.kit_path('qa-runs'), run or '', 'run.json')) or {}).get('started')
        return util.parse_at(st)
    m = re.match(r'^(\d{4}-\d{2}-\d{2})(?:-(\d{2})(\d{2})(\d{2}))?(?:-|$)', run)
    if m:
        return util.parse_at(f"{m.group(1)}T{m.group(2) or '00'}:{m.group(3) or '00'}:{m.group(4) or '00'}")


def canon_mr(m):
    """Get-CanonMr: <alias>!<iid> -> <repo name>!<iid>."""
    mm = re.match(r'^(?P<r>[\w.-]+)!(?P<i>\d+)$', str(m or ''))
    if not mm:
        return m
    rp = next((r for r in _repos() if r.get('name') == mm['r'] or mm['r'] in _ls(r.get('aliases'))), None)
    return f"{rp['name']}!{mm['i']}" if rp else m


def _c(m):
    return canon_mr(util.mr_ref(m))


def _repo_of(m):
    return util.mr_ref(m).split('!')[0].split('/')[-1]


_MR_TB = None
_MR_CH = {}


def mr_tb_memo():
    """Return memoized MR -> target branch map seeded once from pokey merged-MR cache."""
    global _MR_TB
    if _MR_TB is None:
        _MR_TB = {}
        rc = jsonio.read_json(osp.join(paths.kit_path('cache'), 'deployed-rows.json'))
        if isinstance(rc, dict):
            for k, v in rc.items():
                tb = ((v or {}).get('mr') or {}).get('target_branch') if k.startswith('mr|') else None
                if tb:
                    _MR_TB[k[3:]] = tb
    return _MR_TB


def mr_target_branch(mr, fx=None):
    """Resolve and cache target branch for MR ref or dict."""
    c = _c(mr)
    if fx:
        return (_mem(fx.get('mrs'), mr) or _mem(fx.get('mrs'), c) or {}).get('targetBranch')
    memo = mr_tb_memo()
    if c in memo:
        return memo[c]
    rn, _, iid = c.partition('!')
    try:
        v = (host.invoke('mr.get', {'repo': host.host_project(rn.split('/')[-1], raw=True), 'n': iid}) or {}).get('target_branch')
    except Exception:
        v = None
    if v:
        memo[c] = v
    return v


def mr_changes(c):
    """A merged MR's changes, once per run (deploy targets and product paths share it); a failed call is {} and not kept."""
    if c not in _MR_CH:
        rn, _, iid = c.partition('!')
        try:
            ch = host.invoke('mr.changes', {'repo': host.host_project(rn.split('/')[-1], raw=True), 'n': iid}) or {}
        except Exception:
            return {}
        _MR_CH[c] = ch if isinstance(ch, dict) else {}
    return _MR_CH[c]


def mr_deploy_targets(mr, repos, fx=None, until=None, no_paths=False):
    """Get-MrDeployTargets: the targets an MR feeds (deploys[].from / paths); a failed or cut lookup keeps the deploy."""
    c = _c(mr)
    rn = c.split('!')[0].split('/')[-1]
    rp = next((r for r in repos if r.get('name') == rn), {})
    deps = [d for d in _ls(rp.get('deploys')) if isinstance(d, dict) and d.get('target')]
    from pokey.lib import deployed
    filt = len([d for d in deps if d.get('from') or deployed.deploy_paths(d)])
    if (not filt and len([d for d in deps if d.get('branch')]) < 2) or (until and util.now() > until):
        return _uniq([d['target'] for d in deps])
    fm = (_mem(fx.get('mrs'), mr) or _mem(fx.get('mrs'), c) or {}) if fx else None
    tb = mr_target_branch(mr, fx)
    own = [d for d in deps if d.get('branch') and d.get('branch') == tb]
    if own:
        return _uniq([d['target'] for d in own])
    if not filt:
        return _uniq([d['target'] for d in deps])
    deps = [d for d in deps if not d.get('from') or not tb or tb in _ls(d.get('from'))]
    files, cut = [], False
    if not no_paths and any(deployed.deploy_paths(d) for d in deps):
        ch = {'changes': [{'new_path': p} for p in _ls(fm.get('paths'))], 'overflow': fm.get('overflow')} if fx else mr_changes(c)
        chs = _ls(ch.get('changes')) if isinstance(ch, dict) else []
        files = _uniq([p for x in chs for p in (x.get('new_path'), x.get('old_path')) if p])
        cut = bool(ch.get('overflow') if isinstance(ch, dict) else False) or len(chs) >= 100
    return _uniq([d['target'] for d in deps if cut or not files or deployed.deploy_touched(d, files)])


def deployed_by_ancestry(mrs, repos, targets, days=14, until=None):
    """Get-DeployedByAncestry: MRs in a CI deploy's last green job (mr|target -> detail); past until the rest is probed."""
    until = until or util.now() + datetime.timedelta(seconds=util.fparam('deploy.planTimeoutSec') / 3)
    hit = {}
    os.environ['GIT_TERMINAL_PROMPT'] = '0'
    from pokey.lib import deployed
    for rp in repos:
        if util.now() > until:
            break
        d_ = str(rp.get('checkout') or '')
        deps = [d for d in _ls(rp.get('deploys')) if d.get('target') in targets and d.get('branch') and d.get('job') and deployed.deploy_kind(d) == 'ci-job']
        want = {}
        for m in mrs:
            mm = re.match(f"^{re.escape(str(rp.get('name')))}!(\\d+)$", _c(m) or '')
            if mm:
                want[mm.group(1)] = m
        if not want or not deps or not d_ or not osp.exists(d_):
            continue
        p = host.host_project(rp['name'], raw=True)
        sha_of, tbs, got, det = {}, {}, {}, {}
        after = (util.now() - datetime.timedelta(days=days + 1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        for pg in range(1, 6):
            if len(sha_of) >= len(want) or util.now() >= until:
                break
            try:
                page = [x for x in (host.invoke('mr.list', {'repo': p, 'state': 'merged', 'updated_after': after, 'order_by': 'updated_at', 'per_page': 100, 'page': pg}) or []) if x]
            except Exception:
                page = []
            for x in page:
                s = next((v for v in (x.get('squash_commit_sha'), x.get('merge_commit_sha'), x.get('sha')) if v), None)
                if s and str(x.get('iid')) in want:
                    sha_of[str(x['iid'])] = s
                    if x.get('target_branch'):
                        tbs[x['target_branch']] = 1
            if len(page) < 100:
                break
        if not sha_of:
            continue
        host.git_fetch(d_, max(10, int((until - util.now()).total_seconds())), _uniq([d['branch'] for d in deps] + list(tbs)))
        r = proc.run_exe('git', ['-C', d_, 'cat-file', '--batch-check'], stdin='\n'.join(_uniq(sha_of.values())) + '\n')
        known = [ln.split(' ')[0] for ln in r.out.splitlines() if re.match(r'^\S+ commit ', ln)]
        if not known:
            continue
        for d in deps:
            if util.now() > until:
                break
            base = None
            try:
                runs = [x for x in (host.invoke('ci.runs', {'repo': p, 'ref': d['branch'], 'per_page': 10}) or []) if x and x.get('sha')]
            except Exception:
                runs = []
            for pl in runs:
                try:
                    job = next((j for j in (host.invoke('ci.jobs', {'repo': p, 'id': pl.get('id')}) or []) if _like(j.get('name'), d['job'])), None)
                except Exception:
                    job = None
                if host.ci_state(str((job or {}).get('status') or '')) == 'success':
                    base = str(pl['sha'])
                    break
            if not base:
                continue
            r = proc.run_exe('git', ['-C', d_, 'rev-list', '--stdin', f'^{base}'], stdin='\n'.join(known) + '\n')
            if r.code:
                continue
            miss = set(r.out.split())
            for i, s in sha_of.items():
                if s in known and s not in miss:
                    key = f'{want[i]}|{d["target"]}'
                    got[key] = got.get(key, 0) + 1
                    det[key] = f"{d['job']} finished on {base[:8]}, which holds {s[:8]}"
        for key, n in got.items():
            tgt = key.split('|', 1)[1]
            if n == len([d for d in _ls(rp.get('deploys')) if d.get('target') == tgt]):
                hit[key] = det[key]
    return hit


def _like(s, pat):
    import fnmatch
    return fnmatch.fnmatchcase(str(s or '').lower(), str(pat or '').lower())


class Child:
    """A kit child (python entry) read line by line; on its deadline the tree is killed and the lines read so far stay."""
    def __init__(self, skill, args, on_line=None):
        self.out, self.err, self.on_line = [], [], on_line
        argv = [proc.python_exe(), '-X', 'utf8', proc.kit_entry(skill), *map(str, args)]
        self.p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
        self.t1 = threading.Thread(target=self._read, daemon=True)
        self.t2 = threading.Thread(target=lambda: self.err.append(self.p.stderr.read() or ''), daemon=True)
        self.t1.start()
        self.t2.start()

    def _read(self):
        for ln in self.p.stdout:
            ln = ln.rstrip('\r\n')
            self.out.append(ln)
            if self.on_line:
                try:
                    self.on_line(ln)
                except Exception:
                    pass

    def wait(self, sec):
        """True when it exited within sec; else killed (its lines kept)."""
        try:
            self.p.wait(timeout=max(0.0, sec))
            fin = True
        except subprocess.TimeoutExpired:
            proc.kill_tree(self.p.pid)
            fin = False
        self.t1.join(2 if fin else 5)
        self.t2.join(0.3 if fin else 1)
        return fin

    @property
    def code(self):
        return self.p.returncode


def _rows(lines):
    out = []
    for ln in lines:
        if not re.match(r'^\s*[\[{]', ln):
            continue
        try:
            x = json.loads(ln)
        except ValueError:
            continue
        out.extend(x if isinstance(x, list) else [x])
    return [x for x in out if isinstance(x, dict)]


def _cursor_hash(s):
    return paths.hash_text(s, 'SHA1')[:8]


# ---- intest: promoted tasks live on a test env -> inTest
def track_blocker(task_id, trk=None, status=''):
    """Why a tracked task is not promoted yet, as ' (<why>; track ...)' from its track record; '' when untracked."""
    o = ((trk if trk is not None else jsonio.read_tracking()) or {}).get('tasks', {}).get(task_id)
    if not isinstance(o, dict):
        return ' (not tracked: bossy.py track add -Task ' + task_id + ')'
    mrs = [m for m in _ls(o.get('mrs')) if m]
    why = (f"promotion held: {o['holdPromotion']}" if o.get('holdPromotion') else 'no MRs tracked (fix MRs: track add)' if not mrs
           else f'failed testing, no fix MR marked (track add -Task {task_id} -Mrs <fix MR>)' if tracker.status_is(status, 'failedTesting') and not any(_ls(o.get('routedMrs')))
           else str(o.get('lagLine') or '') or ('all MRs merged, promotion pending' if o.get('mergedSeenAt') else f"open MR(s): {', '.join(mrs)}"))
    rts = [str(x.get('to')) for x in _ls(o.get('routes')) if isinstance(x, dict) and x.get('to')]
    route = f"; routed to {', '.join(rts)}, no fix MR yet" if rts and not any(_ls(o.get('routedMrs'))) else ''
    return f' ({why}{route}; bossy.py track show {task_id})'


KEPT_SCOPE, KEPT_SUBS, HELD = 'kept (its scope has no inTest status)', 'kept (follows its subtasks)', 'held (onHold)'


def keep_why(info):
    """Why tracker set_status would keep a live task out of inTest ('' = it moves): the dry run's KEPT line."""
    from crafty.lib import task_items as ti
    sc = str(info.get('list') or '')
    if sc and not ti.role_names('inTest', sc):
        return f'scope {sc} has no inTest status (step skipped; crafty.py tracker roles {sc})'
    opn = ti.open_subtasks(info)
    keys = [ti.tracker_status_key(str(s.get('status') or ''), sc) for s in opn]
    if opn and ti.parent_status_target(ti.tracker_status_key(str(info.get('status') or ''), sc), keys) != 'inTest':
        return f'not set to inTest: it follows its {len(opn)} open subtask(s)'
    return ''


def intest_probe_sec(budget_sec, timeout_sec, start):
    """Compute bounded probe timeout in seconds from budget headroom (floor: one round; unbudgeted: 10x round per K31)."""
    return max(timeout_sec + 10.0, budget_sec - (time.time() - start)) if budget_sec > 0 else 10.0 * timeout_sec


def mark_in_test(apply=False, quiet=False, task=(), timeout_sec=100, days=14, from_mrs=(), budget_sec=-1, env=(), since=''):
    """Record and print in-test marker lines streaming progress as probes complete."""
    env = _uniq(config.split_list(list(env or [])))
    task = [k for t in (task or []) for k in re.split(r'[,\s]+', str(t)) if k]
    from_mrs = [k for m in (from_mrs or []) for k in re.split(r'[,\s]+', str(m)) if k]
    due_h = util.fparam('deploy.inTestDueHours') or 24
    reached = {}   # -Env: MR -> tasks that reached the env branches (deploy compare), kit-recorded or not
    if env and not from_mrs and not task:   # -Task names the tasks: no env sweep
        recs = [r for r in log.read_log(['deploy-log'], util.now() - datetime.timedelta(days=days)) if r.get('event') == 'record' and str(r.get('target')) in env]
        cut = util.now() - datetime.timedelta(hours=due_h)
        recent = [r for r in recs if (util.parse_at(r.get('at')) or cut) >= cut]
        if not recent:
            last = {}
            for r in recs:
                last[r.get('target')] = r
            recent = list(last.values())
        # per env: a record with no MRs and no batch hides what it shipped: any env's newest one checks every promoted task; else the MRs after it
        rm, by_env = lambda r: _ls(r.get('mrs')) or _ls(r.get('batch')), {}
        for r in sorted(recent, key=lambda r: str(r.get('at') or '')):
            by_env.setdefault(r.get('target'), []).append(r)
        cut = {e: max((i for i, r in enumerate(rs) if not rm(r)), default=-1) for e, rs in by_env.items()}
        full = any(cut[e] == len(rs) - 1 for e, rs in by_env.items())
        from_mrs = [] if full else _uniq([m for e, rs in by_env.items() for r in rs[cut[e] + 1:] for m in rm(r)])
        if not full:   # deploys done outside the kit: what reached the env branches in -Since (else -Days)
            from bossy.lib import deploy_compare
            try:
                g_since = deploy_compare.when(since) or util.now() - datetime.timedelta(days=days)
            except ValueError:
                g_since = util.now() - datetime.timedelta(days=days)
            reached, lines = deploy_compare.reached_mrs(env, g_since)
            for ln in ([] if quiet else lines):
                print(ln)
            from_mrs = _uniq(from_mrs + list(reached))
            if not from_mrs:
                print(f"mark-in-test: no deploy record for {', '.join(env)} and no MR reached its branches: nothing to check (deploy record -Env <target> -Mrs <refs>, or pass -Mrs)")
                return
    if budget_sec < 0:
        budget_sec = max(50, timeout_sec + 30) if (from_mrs or task) else max(240, timeout_sec + 30)
    t0 = time.time()

    def prog(s):
        if not quiet:
            print(f'intest {int(time.time() - t0)}s {s}', file=sys.stderr)

    def out(s):
        if not quiet or s.startswith('MARKED'):
            print(s, flush=True)

    track = jsonio.read_tracking()['tasks']
    mapped, scoped = [], bool(from_mrs)
    for m in from_mrs:
        c = _c(m)
        rn, _, iid = c.partition('!')
        own = [k for k, t in track.items() if not re.search(r'!|\s', k) and c in [_c(x) for x in _ls((t or {}).get('mrs'))]]
        if not own and reached.get(c):   # named only by a reached MR (anyone's deploy): its tasks move whoever the assignee
            own = list(reached[c])
        rx = util.task_tag_rx()
        if not own and rx and c not in reached:   # deploy compare already read a reached MR's title and branch
            try:
                title = str((host.invoke('mr.get', {'repo': host.host_project(rn.split('/')[-1], raw=True), 'n': iid}) or {}).get('title') or '')
            except Exception:
                title = ''
            mm = re.search(rx, title)
            if mm:
                own = [mm.group('id')]
        out(f"MAP   {c} -> {', '.join(own) if own else 'no task (untracked, no tag in its title)'}")
        mapped += own
    cand = {}
    for id_ in ([k for k in track] if (not scoped or task) else []):
        o = track[id_] or {}
        done_at = util.parse_at(o.get('doneAt'))
        if task or (o.get('done') and done_at and (util.now() - done_at).days <= days) or (not o.get('done') and any(_ls(o.get('routedMrs')))):   # a failed task's fix MRs
            cand[id_] = {'mrs': _ls(o.get('mrs')), 'name': ''}
    n_kit, n_list = len(cand), 0
    src_role = next((r for r in ('promoted', 'review', 'inProgress') if not tracker.status_off(r)), 'promoted')
    lists = [] if (scoped or task) else _uniq([x for x in _ls(config.value('trackerLists', []))])
    for l in lists:
        try:
            arr = tracker.get_tasks(l, src_role) or []
        except Exception as e:
            print(f'WARNING: mark-in-test: list {l} lookup failed: {e}', file=sys.stderr)
            arr = []
        for t in arr:
            if t.get('id') not in cand:
                cand[t['id']] = {'mrs': [], 'name': t.get('name') or ''}
                n_list += 1
            elif not cand[t['id']]['name']:
                cand[t['id']]['name'] = t.get('name') or ''
    if task:
        cand = {k: v for k, v in cand.items() if k in task}
        for k in task:
            cand.setdefault(k, {'mrs': [], 'name': ''})
    for k in _uniq(mapped):
        if k not in cand and (not task or k in task):   # -Task filters -Mrs too
            cand[k] = {'mrs': _ls((track.get(k) or {}).get('mrs')), 'name': ''}
            n_kit += 1
    first = _uniq([k for k in mapped + task if k and k in cand])
    scope = ','.join(sorted(set(_c(m) for m in from_mrs))) if scoped else 'all'
    cur_key = '-'.join(env) if env else ('mrs-' + _cursor_hash(scope) if scoped else 'all')
    cur_f = None if task else osp.join(paths.kit_path('deploys', create=True), f"intest-cursor-{paths.slug(cur_key + ('' if apply else '-dry'))}.json")
    cur = jsonio.read_json(cur_f) if cur_f and osp.exists(cur_f) else None
    started = util.parse_at((cur or {}).get('startedAt')) if isinstance(cur, dict) else None
    if not isinstance(cur, dict) or str(cur.get('scope')) != scope or not _ls(cur.get('left')) or not started or started < util.now() - datetime.timedelta(hours=due_h):
        rest = sorted([k for k in cand if k not in first], key=lambda k: k)
        rest.sort(key=lambda k: util.parse_at((track.get(k) or {}).get('doneAt')) or datetime.datetime.min.replace(tzinfo=UTC), reverse=True)
        cur = {'scope': scope, 'startedAt': paths.kit_stamp(), 'page': 0, 'done': [], 'left': first + rest}
    cur['page'] = int(cur.get('page') or 0) + 1
    cur_done = set(x for x in _ls(cur.get('done')))
    order = _uniq([k for k in first + _ls(cur.get('left')) + list(cand) if k in cand and k not in cur_done])
    first = [k for k in first if k not in cur_done]
    cand = {k: cand[k] for k in order}
    product_targets, repos = _ls(config.value('productTargets', [])), _repos()
    rec_of = {}
    for x in log.read_log(['deploy-log'], datetime.datetime(2000, 1, 1, tzinfo=UTC)):
        for m in _ls(x.get('mrs')):
            rec_of[f"{_c(m)}|{x.get('target')}"] = 1

    def mr_paths(mr):
        return [x.get('new_path') for x in _ls(mr_changes(_c(mr)).get('changes')) if isinstance(x, dict) and x.get('new_path')]

    gone, tally, ready, held_out = [], {}, [], {}

    def add(outcome, detail):
        tally.setdefault(outcome, []).append(detail)

    n_it, chk, unpr, queue = 0, [], [], list(cand)
    for id_ in queue:
        n_it += 1
        if budget_sec and id_ not in first and n_it > len(first) + 1 and time.time() - t0 > 0.6 * budget_sec:
            add('not checked (time budget)', id_)
            out(f'SKIP  {id_}  not checked: time budget (the next run starts with it)')
            continue
        prog(f'task {n_it}/{len(cand)} {id_}')
        chk.append(id_)
        try:
            info = tracker.get_task(id_)
        except Exception as e:
            if jsonio.remove_gone_task(id_, e):
                gone.append(id_)
                add('deleted in the tracker', id_)
                out(f'GONE  {id_}  deleted in the tracker: skipped, no longer tracked')
            else:
                add('unreadable', f'{id_}: {e}')
                out(f'ERROR {id_}  tracker view failed: {e}')
            continue
        if not info:
            add('unreadable', f'{id_}: the tracker returned nothing')
            out(f'SKIP  {id_}  the tracker returned nothing')
            continue
        st = str(info.get('status') or '')
        for s in (_ls(info.get('subtasks')) if id_ in task else []):   # a named parent: its subtasks move it, in this same probe
            sid = str(s.get('id') or '') if isinstance(s, dict) else ''
            if sid and sid not in cand and tracker.status_is(str(s.get('status') or ''), [src_role, 'failedTesting']):
                cand[sid] = {'mrs': _ls((track.get(sid) or {}).get('mrs')), 'name': str(s.get('name') or '')}
                queue.append(sid)
                first.append(sid)
        sc, opn = str(info.get('list') or ''), []
        held = tracker.status_is(st, 'onHold', sc)
        if held:   # never moved on its own; to inTest once every MR and open subtask is live (owner 2026-12-21)
            opn = [s for s in _ls(info.get('subtasks')) if isinstance(s, dict) and not tracker.status_is(str(s.get('status') or ''), 'closed', sc)]
            lag = [f"{s.get('id')} '{s.get('status')}'" for s in opn if not tracker.status_is(str(s.get('status') or ''), 'inTest', sc)]
            if lag:   # said after the moves: its subtasks queued here may move it (rollup)
                add(HELD, id_)
                held_out[id_] = f"HELD  {id_}  status '{st}': open subtask(s) not in test: {', '.join(lag)} | {(info.get('name') or '')[:70]}"
                continue
        elif st and not tracker.hook('tracker_status_key')(st, sc):
            from crafty.lib.task_items import unmapped_status
            unmapped_status(st, sc)
        fix = [m for m in _ls((track.get(id_) or {}).get('routedMrs')) if m] if tracker.status_is(st, 'failedTesting') else []   # failed testing: its fix MRs decide
        if not fix and not held and not tracker.status_is(st, src_role):
            add('already closed' if tracker.status_is(st, 'closed') else 'already in test' if tracker.status_is(st, 'inTest') else f"now '{st}'", id_)
            o = track.get(id_) or {}
            opn = [s for s in _ls(info.get('subtasks')) if isinstance(s, dict) and not tracker.status_is(str(s.get('status') or ''), 'closed')]   # a parent follows its open subtasks
            on = _ls(o.get('liveOn')) if o.get('done') and not o.get('holdPromotion') and not opn and not tracker.status_is(st, ['closed', 'inTest', 'failedTesting']) else []
            out(f"LIVE  {id_}  status '{st}', every MR live on {', '.join(on)}, not {src_role}{track_blocker(id_, {'tasks': track}, st)}" if on else
                f"SKIP  {id_}  status '{st}', not {src_role}{track_blocker(id_, {'tasks': track}, st) if not tracker.status_is(st, ['closed', 'inTest']) else ''}")
            continue
        name = info.get('name') or cand[id_]['name'] or ''
        short = name[:70]
        mrs = fix or [m for m in cand[id_]['mrs'] if m]
        conf = config.conf()
        if not mrs and conf.tracker_repos:
            tag = f'{conf.tracker_tag}{id_}'
            for r in _ls(conf.tracker_repos):
                for m in _ls(host.invoke('mr.list', {'repo': host.host_project(r, raw=True), 'search': tag, 'state': 'merged', 'per_page': 20})):
                    if m.get('iid') and re.search(re.escape(tag), f"{m.get('title')} {m.get('source_branch')}", re.I):
                        mrs.append(f"{r}!{m['iid']}")
            mrs = _uniq(mrs)
        if not mrs and not opn and held:
            add(HELD, id_)
            out(f"HELD  {id_}  status '{st}': no MRs and no open subtask to prove it live | {short}")
            continue
        if not mrs and not opn:
            add('no MRs found', id_)
            out(f'SKIP  {id_}  no MRs found | {short}')
            continue
        ready.append({'id': id_, 'short': short, 'mrs': mrs, 'fix': bool(fix), 'subs': len(opn), 'info': info})
    # ONE deployed probe for every task's MRs; rounds re-probe what its -TimeoutSec left (K31)
    rows_of, why_of, rnd = {}, {}, 0
    probe_end = time.time() + intest_probe_sec(budget_sec, timeout_sec, t0)
    todo = _uniq([_c(m) for rd in ready for m in rd['mrs']])
    while todo:
        prog(f'probe round {rnd + 1}: {len(todo)} MR(s)')
        rnd += 1
        cap = int(max(5.0, min(timeout_sec * 1.5 + 5.0, probe_end - time.time())))
        ch = Child('pokey', ['deployed', '-Mrs', ','.join(todo), '-Lines', '-Exclude', no_test_rx(intest=True), '-TimeoutSec', timeout_sec])
        t1 = time.time()
        fin = ch.wait(cap)
        params.add_elapsed('deploy.deployedTimeoutSec', time.time() - t1, failed=not fin)
        got, skip, last_mr = {}, {}, None
        for x in _rows(ch.out):
            if not x.get('mr'):
                continue
            k = _c(x['mr'])
            if x.get('state') == 'UNKNOWN' and str(x.get('detail') or '').startswith('not checked:'):
                skip[k] = 1
                continue
            got.setdefault(k, []).append(x)
            last_mr = k
        if not fin and last_mr:
            got.pop(last_mr, None)
        rows_of.update(got)
        if fin:
            for k in todo:
                if k not in got and k not in skip:
                    rows_of[k] = []
        done = len([k for k in todo if k in rows_of])
        todo = [k for k in todo if k not in rows_of]
        if todo and not done:
            err = next((l for l in ''.join(ch.err).splitlines() if l.strip()), '')
            for k in todo:
                why_of[k] = (f'{k} deployed check timed out after {cap} s (deploy.deployedTimeoutSec, round {rnd})' if not fin
                             else f"{k} not checked: round {rnd} checked none of {len(todo)} MR(s){f' ({err})' if err else ''}")
            break
        if todo and time.time() > probe_end:
            for k in todo:
                why_of[k] = f'{k} not checked: the probe used its {int(probe_end - t0)} s budget in {rnd} round(s); run deploy intest again'
            break
    if rnd > 1:
        out(f"PROBE {len(rows_of)} MR(s) checked in {rnd} round(s){f', {len(why_of)} left: ' + ', '.join(why_of) if why_of else ''}")
    ig_mr = [_c(k) for k in ((jsonio.read_state(paths.kit_path('mr-ignore')) or {}).get('mrs') or {})]
    lanes_rx, hot_t = no_test_rx(True), intest_targets()
    from pokey.lib import deployed
    for rd in ready:
        id_, short, mrs = rd['id'], rd['short'], rd['mrs']
        live, why, unprobed = [], None, False
        for mr in mrs:
            mk = _c(mr)
            if mk not in rows_of:
                why = why_of.get(mk) or f'{mr} not checked'
                unprobed = 'budget' in why
                break
            rows = rows_of[mk]
            if mk in ig_mr and any(r.get('state') == 'NOT-MERGED' and str(r.get('detail')) == 'closed' for r in rows):
                continue
            ok = [r for r in rows if r.get('state') == 'DEPLOYED' and not re.search(lanes_rx, str(r.get('target') or ''), re.I)]
            hot = _uniq([str(r.get('target')) for r in rows if r.get('state') == 'DEPLOYED' and r.get('target') in hot_t])
            if hot:   # live on a deploys[].inTest target (a critical pick): enough, whatever else it feeds
                live.append(f"{mr} on {'+'.join(hot)}")
                continue
            missing, matched, need = [], False, []
            rn = mk.split('!')[0].split('/')[-1]
            rp = next((r for r in repos if r.get('name') == rn), {})
            deps = [d for d in _ls(rp.get('deploys')) if d.get('target') and not re.search(lanes_rx, d['target'], re.I)]
            pathy = [d for d in deps if d.get('from') or deployed.deploy_paths(d)]
            tb = mr_target_branch(mr, None) if (len([d for d in deps if d.get('branch')]) >= 2 or pathy) else None
            dm = bool(tb and any(d.get('branch') == tb for d in deps))
            fed = [t for t in mr_deploy_targets(mr, repos) if t in [d['target'] for d in deps]] if (dm or pathy) else []
            tst = [r for r in rows if not re.search(lanes_rx, str(r.get('target') or ''), re.I)]
            if not fed and not ok and tst and not [r for r in tst if r.get('state') != 'N/A']:
                live.append(f'{mr} n/a on every test target')
                continue
            if fed:
                missing = [t for t in fed if not any(r.get('target') == t for r in ok) and not (dm and rec_of.get(f'{mk}|{t}'))]
                need = [f'^{re.escape(t)}$' for t in missing]
                if not missing:
                    live.append(f"{mr} on {'+'.join(fed)}")
                    continue
                matched = True
            pts = mr_paths(mr) if not fed else []
            for pt in ([] if fed else product_targets):
                if any(re.search(pt.get('pathRegex', ''), p) for p in pts):
                    matched = True
                    if not any(re.search(pt.get('targetRegex', ''), str(r.get('target') or '')) for r in ok):
                        missing.append(pt.get('label'))
                        need.append(pt.get('targetRegex'))
            if not matched and not ok:
                missing.append('any test env')
            if ok and not missing:
                live.append(f"{mr} on {'+'.join(r.get('target') for r in ok)}")
                continue
            r0 = next((r for r in rows if r.get('state') not in ('DEPLOYED', 'N/A') and (not need or any(re.search(n, str(r.get('target') or '')) for n in need))), None)
            why = f"{mr} not live on: {', '.join(missing) if missing else 'a test env'}" + (f" ({r0.get('state')}: {r0.get('detail')})" if r0 else '')
            break
        if not why and not live and rd['subs']:   # a held parent with no MRs: its open subtasks, all in test, prove it
            live = [f"{rd['subs']} open subtask(s) in test"]
        if not why and not live:
            why = f'its only MRs are closed and ignored (bossy.py track remove -Task {id_} -Mrs <ref>)'
        if unprobed:
            add('not checked (time budget)', id_)
            unpr.append(id_)
            out(f'SKIP  {id_}  not checked: {why}')
            continue
        if why:
            add('not deployed yet', id_)
            out(f'WAIT  {id_}  {why} | {short}')
            continue
        now_t = jsonio.read_state(paths.task_file(id_)) or {}
        late = [m for m in _ls((now_t.get('track') if isinstance(now_t.get('track'), dict) else jsonio.read_tracking()['tasks'].get(id_) or {}).get('mrs'))
                if _c(m) not in {_c(x) for x in _ls((track.get(id_) or {}).get('mrs'))}]
        if late:   # tracked while this run probed (12-11: a merged, undeployed fix MR; its task went in test on the old MRs)
            add('not deployed yet', id_)
            out(f"WAIT  {id_}  {', '.join(late)} tracked since this check began: the next run probes it | {short}")
            continue
        stale = f"STALE {id_}  failed testing, fix MRs deployed ({'; '.join(live)}): " if rd.get('fix') else ''
        kw = '' if apply else keep_why(rd['info'])
        if kw:   # the dry run says what -Apply does (12-21: MARK here, KEPT under -Apply)
            add(KEPT_SCOPE if 'has no inTest status' in kw else KEPT_SUBS, id_)
            out(f'KEPT  {id_}  would keep it: {kw} | {short}')
            continue
        if not apply:
            add('would move to in test (no -Apply)', id_)
            out(f"MARK  {id_}  would set in test ({'; '.join(live)}) | {short}")
            if stale:
                out(stale + 'not moved (no -Apply)')
            continue
        try:
            r = str(tracker.set_status(id_, 'inTest', '', 'deploy-intest') or '')
            mm = re.match(r'^SKIPPED: (.*)', r)
            if mm:
                add(KEPT_SCOPE if 'has no inTest status' in mm.group(1) else KEPT_SUBS, id_)
                out(f'KEPT  {id_}  {mm.group(1)} | {short}')
                if stale:
                    out(stale + mm.group(1))
                continue
            add('moved to in test', id_)
            out(f"MARKED  {id_}  in test ({'; '.join(live)}) | {short}")
            if stale:
                from bossy.lib import track as trk
                trk.retire_fix(id_)
        except Exception as e:
            add('blocked', f'{id_}: {e}')
            out(stale + str(e) if stale else f'ERROR {id_}  could not set status: {e}')
    for h, ln in held_out.items():   # a subtask moved here may have rolled its held parent up to inTest
        if apply and tally.get('moved to in test'):
            try:
                tracker.clear_memo(h)
                hi = tracker.get_task(h) or {}
            except Exception:
                hi = {}
            if tracker.status_is(str(hi.get('status') or ''), 'inTest', str(hi.get('list') or '')):
                tally[HELD].remove(h)
                tally[HELD] or tally.pop(HELD)
                add('moved to in test', h)
                out(f'MARKED  {h}  in test (its open subtasks moved it) | {ln.rsplit(" | ", 1)[-1]}')
                continue
        out(ln)
    sw = None
    if cur_f:
        cur['done'] = _uniq(list(cur_done) + [k for k in chk if k not in unpr])
        cur['left'] = _uniq(unpr + [k for k in order if k not in chk])
        try:
            jsonio.write_atomic(cur_f, json.dumps(cur, separators=(',', ':')))
        except OSError:
            pass
        if apply and not cur['left']:
            try:
                params.add_obs('deploy.inTestDueHours', (util.now() - util.parse_at(cur['startedAt'])).total_seconds() / 3600)
            except Exception:
                pass
        sw = {'page': cur['page'], 'done': len(cur['done']), 'left': len(cur['left']), 'file': osp.basename(cur_f)}
    if not quiet or gone or 'blocked' in tally or 'unreadable' in tally:
        for l in intest_summary(len(cand), n_kit, n_list, days, bool(task or scoped), tally, sw):
            print(l)


def intest_summary(total, from_kit, from_lists, days, named, tally, sweep):
    """Format the mark-in-test summary line together with its dashboard page line."""
    src = 'the tasks named (-Task / -Mrs / -Env)' if named else ', '.join(
        ([f'{from_kit} promoted by the kit in {days} d, subtasks included'] if from_kit else []) + ([f'{from_lists} more promoted in trackerLists'] if from_lists else []))
    order = ['moved to in test', 'would move to in test (no -Apply)', 'already closed', 'already in test'] + [k for k in tally if k.startswith('now ')] + \
        [KEPT_SCOPE, KEPT_SUBS, HELD, 'not deployed yet', 'no MRs found', 'not checked (time budget)', 'blocked', 'unreadable', 'deleted in the tracker']
    parts = []
    for k in [k for k in order if k in tally] + [k for k in tally if k not in order]:   # every outcome counted (12-21: 5 kept tasks went unsaid)
        v = tally[k]
        if k in ('blocked', 'unreadable', 'deleted in the tracker'):
            parts.append(f"{len(v)} {k} ({'; '.join(v)})")
        elif k == 'not checked (time budget)':
            parts.append(f"{len(v)} {k} ({'; '.join(v[:5])}{f'; +{len(v) - 5} more' if len(v) > 5 else ''}; run deploy intest again: the next page starts with them)")
        else:
            parts.append(f'{len(v)} {k}')
    left = len(tally.get('not checked (time budget)', []))
    yield f"mark-in-test: {f'{total - left} of ' if left else ''}{total} task(s) checked{f' ({src})' if src else ''}: {', '.join(parts) if parts else 'nothing to do'}"
    if sweep and sweep.get('left'):
        yield f"PAGE  {sweep['left']} task(s) left in this sweep (page {sweep['page']}, {sweep['done']} done; cursor {sweep['file']}): run deploy intest again (same flags): it goes on with them"
    elif left:
        yield f'PAGE  {left} task(s) left by the time budget: run deploy intest again (same flags): it resumes with them'
    elif sweep and sweep.get('page', 0) > 1:
        yield f"SWEEP done in {sweep['page']} page(s): {sweep['done']} task(s) checked"


# ---- deploy: the verb
@cli.aliases(task=['Item', 'Tasks'], timeout_sec=['TimeoutSeconds'])
def deploy(action: str = 'plan', *, env: list = None, mrs: list = None, run='', note='', by='owner', json_=False, offline='', days: int = 14,
           repo: list = None, to='', from_='', commit='', branch='', check='', push=False, mr=False, decision='', wait_minutes: int = None,
           history: int = 300, service='', recheck_seconds: int = 120, ungated=False, agent='', prose_ok='', after: list = None,
           strict: list = None, mode='', started: list = None, finished: list = None, apply=False, quiet=False, task: list = None,
           timeout_sec: int = None, since='', until=''):
    """Trigger or poll deployment (`bossy.py deploy`)."""
    acts = ('plan', 'request', 'record', 'merge', 'pick', 'intest', 'restart', 'run', 'schedule', 'watch', 'compare')
    if action not in acts:
        cli.stop(f"deploy: unknown action '{action}' ({' | '.join(acts)})")
    envs = _uniq(config.split_list(env or []))
    mrs_l = config.split_list(mrs or [])
    repo_s = ' '.join(repo or [])
    timeout_sec = timeout_sec if timeout_sec is not None else int(util.fparam('deploy.deployedTimeoutSec') or 100)
    if action in ('schedule', 'watch'):
        from bossy.lib import deploy_schedule as ds
        if not envs:
            print('usage: deploy schedule -Env <target>[,..] [-Mrs <refs> | -Repo <names>] [-After <consumer>=<producer>,..] [-Strict ..] [-Mode auto|parallel|serial] [-Decision <id>] [-Json] · deploy watch -Env <target>[,..] [-Started <name>=<sha>,..] [-Finished <name>=success|failed|skipped,..] [-Note <why skipped>] [-WaitMinutes]')
            return 2
        if action == 'schedule':
            return ds.schedule(envs, mrs_l, config.split_list(repo or []), config.split_list(after or []), config.split_list(strict or []), mode, decision, json_)
        return ds.watch(envs, config.split_list(started or []), config.split_list(finished or []),
                        wait_minutes if wait_minutes is not None else util.fparam('deploy.pipelineWaitMinutes'), json_, note)
    if action == 'restart':
        if not envs:
            print('usage: deploy restart -Env <target>[,<target>..] [-Service <a,b>] [-WaitMinutes 20] [-Ungated] [-Agent <ids>]')
            return 2
        return deploy_restart(envs, service, wait_minutes if wait_minutes is not None else 20, recheck_seconds, ungated, agent)
    if action == 'merge':
        if not repo_s or not to:
            raise RuntimeError(f"deploy merge: -{'Repo' if not repo_s else 'To'} missing. Usage: bossy.py deploy merge -Repo <checkout> -To <env|deploy branch> [-Branch <its row's branch>] [-From <branch>] [-Commit <sha>] -Mr [-Mrs <refs>] [-Decision <id> -Agent <you>] [-ProseOk '<why>'] (tag deploys: -Push)")
        from bossy.lib.deploy_merge import deploy_merge
        return deploy_merge(repo=repo_s, to=to, branch=branch, from_=from_, commit=commit, check=check, push=push, mr=mr, mrs=mrs or [], decision=decision,
                            wait_minutes=wait_minutes if wait_minutes is not None else 8, history=history, agent=agent, prose_ok=prose_ok)
    if action == 'pick':
        if not repo_s or not to:
            print('usage: deploy pick -Repo <checkout> -To <env> -Mrs <main-line MR refs> [-Branch <row branch>] [-From <branch>] [-Decision <id> -Agent <you>]')
            return 2
        from bossy.lib.deploy_merge import deploy_pick
        return deploy_pick(repo=repo_s, to=to, mrs=mrs_l, branch=branch, from_=from_, decision=decision, agent=agent,
                           wait_minutes=wait_minutes if wait_minutes is not None else 8)
    if action == 'run':
        if not to:
            print('usage: deploy run -To <target> [-Repo <name>] [-Mrs <refs>] [-Decision <id> -Agent <you>]')
            return 2
        return deploy_run(to, repo_s, mrs_l, decision, agent)
    if action == 'compare':
        from bossy.lib import deploy_compare
        return deploy_compare.compare(config.split_list(repo or []), from_, to, envs, since, until, days, json_)
    if action == 'intest':
        return mark_in_test(apply=apply, quiet=quiet, task=task or [], days=days, from_mrs=mrs_l, env=envs, timeout_sec=timeout_sec, since=since)
    return plan(action, envs, mrs_l, run, note, by, json_, offline, days, quiet, timeout_sec, decision)


def _record_env_change(odd, envs, decision, by, note):
    """deploy record of an env outside repos[].deploys: only with an answered deploy word naming that env and a -Note of the change."""
    df = osp.join(paths.kit_path('decisions'), f'{util.id_alias(decision, paths.kit_path("decisions"))}.json')
    with locks.locked(df):
        w = jsonio.read_json(df) or {}
        named = {x.strip().lower() for x in str(w.get('item') or '').split(',')}
        bad = [e for e in odd if e.lower() not in named]
        kind, spent = deploy_word_kind(w.get('answer'), w.get('question')), w.get('usedBy') == 'deploy record'   # one word, one option change
        if w.get('status') != 'answered' or w.get('gate') != 'deploy' or bad or kind in ('no', 'noAll', 'wait') or spent or len(odd) != len(envs) or not note:
            why = ('-Note <the option change> missing' if not note else f"{decision} is no answered deploy word naming {', '.join(bad or odd)}"
                   if w.get('status') != 'answered' or w.get('gate') != 'deploy' or bad else f'{decision} answered {kind}: no go'
                   if kind in ('no', 'noAll', 'wait') else f"{decision} already recorded a change at {w.get('usedAt')}: a new change needs a new word"
                   if spent else 'one env-option change per call (no repos[].deploys target with it)')
            print(f'REFUSED deploy record: {why}; nothing recorded')
            return 1
        w.update(usedAt=w.get('usedAt') or paths.kit_stamp(), usedBy='deploy record', usedFor=odd)
        jsonio.write_state(df, w, 2)
    for e in odd:
        log.write_log('deploy-log', 'record', {'target': e, 'mrs': [], 'by': by, 'note': note, 'decision': w.get('id') or decision, 'kind': 'env-option'})
    print(f"recorded env-option change on {', '.join(odd)} against {w.get('id') or decision} (used): {note}")
    return 0


def _pend_edit(pf, change):
    with locks.locked(pf):
        p = jsonio.read_json(pf) if osp.exists(pf) else None
        p = p if isinstance(p, dict) else {'requests': []}
        change(p)
        jsonio.write_atomic(pf, json.dumps(p, indent=2, ensure_ascii=False))


def deploy_running(to):
    """Return True if a deploy pipeline/marker for target is actively running."""
    j = jsonio.read_json(osp.join(paths.kit_path('deploys'), f'running-{paths.slug(to)}.json'))
    if not isinstance(j, dict) or not j.get('pid'):
        return False
    st = util.parse_at(j.get('start'))
    return bool(proc.pid_alive(int(j['pid']), st.timestamp() + 1 if st else None))


# ---- plan: request, record, plan
MR_OF_MERGE = re.compile(r'See merge request \S*?!(\d+)')   # GitLab: the body line names the MR (a '(#N)' there is an issue)
PR_OF_SUBJECT = (re.compile(r'^Merge pull request #(\d+)'), re.compile(r'\(#(\d+)\)$'))   # GitHub: a merge or squash subject


def riding_mrs(repo, checkout, branch, pin, tracked, github=False):
    """[{mr, tracked, subject}] of every MR a deploy of <branch> up to <pin> carries (first-parent log origin/<branch>..<pin>), tracked or not
    (opsy 2026-12-09: untracked MRs riding in a pinned merge were found only by git log); None: the log failed."""
    r = util.git('log', '--first-parent', '--format=%x1e%s%n%b', f'origin/{branch}..{pin}', cwd=checkout, timeout=60)   # param-ok: hang bound
    if r.code:
        return None
    out = []
    for c in (r.out or '').split('\x1e'):
        c = c.strip()
        m = MR_OF_MERGE.search(c) or (next((x for x in (rx.search(c.split('\n')[0]) for rx in PR_OF_SUBJECT) if x), None) if github else None)
        ref = f'{repo}!{m.group(1)}' if m else ''
        if ref and ref not in [x['mr'] for x in out]:
            out.append({'mr': ref, 'tracked': ref in tracked, 'subject': c.split('\n')[0][:100]})
    return out


def plan_riding(out_plan, repos, decision=''):
    """Each plan target's riding MRs (riding_mrs per repos[].deploys row with a branch and a checkout); the pin: the word's commit, else origin/<from>."""
    from bossy.lib.deploy_merge import decision_pin
    try:
        pin_c = (decision_pin(decision) or {}).get('commit') if decision else ''
    except ValueError:
        pin_c = ''
    tracked = {_c(m) for t in jsonio.read_tracking()['tasks'].values() for m in _ls((t or {}).get('mrs'))}
    gh = host.host_type() == 'github'
    for p in out_plan:
        rides = []
        for r in repos:
            for d in [d for d in _ls(r.get('deploys')) if d.get('target') == p['target'] and d.get('branch') and r.get('checkout')]:
                src = (_ls(d.get('from')) or [r.get('target') or ''])[0]
                got = riding_mrs(str(r['name']), r['checkout'], d['branch'], pin_c, tracked, gh) if pin_c else None
                if got is None and src:   # the pin is another repo's commit: this repo up to its source branch
                    got = riding_mrs(str(r['name']), r['checkout'], d['branch'], f'origin/{src}', tracked, gh)
                if got is None:
                    print(f"deploy plan: riding MRs of {r['name']} -> {p['target']} unknown (git log origin/{d['branch']}..{pin_c or src} failed)", file=sys.stderr)
                rides += [x for x in got or [] if x['mr'] not in [y['mr'] for y in rides]]
        if rides:
            p['riding'] = rides


def plan(action, envs, mrs, run, note, by, json_, offline, days, quiet, timeout_sec, decision=''):
    """Inspect or mutate persistent deploy plan items (`bossy.py plan`)."""
    dd = paths.kit_path('deploys', create=True)
    pf, lg = osp.join(dd, 'pending.json'), paths.kit_path('deploy-log', create=True)
    fx = jsonio.read_json(offline) if offline else None
    if action == 'request':
        if not mrs:
            print('usage: deploy request -Mrs <repo>!<iid>,... -Run <run> [-Note ..]')
            return 2
        from _kit import steps
        if not steps.step_on('steps.dev.deployRequest'):   # every route (buildy, direct verb) reads the one leaf
            sv = steps.step('steps.dev.deployRequest', info=True)
            print(f"deploy request: off (steps.dev.deployRequest): {sv.get('replacement') or 'a person names the MRs'}")
            if json_:
                print(json.dumps([{'trigger': 'off', 'mrs': []}], separators=(',', ':')))
            return
        mrs = [util.mr_ref(m) for m in mrs]
        dv = [_c(m) for t in jsonio.read_tracking()['tasks'].values() if t and ','.join(_ls(t.get('onMerged'))) == 'closed' for m in _ls(t.get('mrs'))]
        no_dep = [m for m in mrs if _c(m) in dv]
        mrs = [m for m in mrs if m not in no_dep]
        if no_dep and not json_:
            print(f"no deploy request for {', '.join(no_dep)}: its task closes on merge (a dev-env change)")
        if not mrs:
            if json_:
                print(json.dumps([{'trigger': 'none', 'mrs': [], 'devEnv': no_dep}], separators=(',', ':')))
            return
        _pend_edit(pf, lambda p: p.__setitem__('requests', _ls(p.get('requests')) + [{'at': util.now().astimezone().strftime('%Y-%m-%dT%H:%M:%S'), 'run': run, 'mrs': mrs, 'note': note}]))
        if not json_:
            print(f"requested a deploy for {', '.join(mrs)} ({run})")
        if quiet:
            if json_:
                trigs = {config.deploy_trigger(d.get('target')) for m in mrs for r in _repos() if r.get('name') == _repo_of(m) for d in _ls(r.get('deploys'))}
                trig = 'ask' if 'ask' in trigs else trigs.pop() if len(trigs) == 1 else str(config.setting('deploy.trigger', 'owner') or 'owner').lower()
                print(json.dumps([{'trigger': trig, 'mrs': mrs}], separators=(',', ':')))
            return
    if action == 'record':
        known = _uniq([d.get('target') for r in _repos() for d in _ls(r.get('deploys')) if d.get('target')])
        odd = [e for e in envs if e not in known]
        if not envs:
            print("usage: deploy record -Env <target>[,<target>..] [-Mrs ..] [-By ..] [-Note ..] · an env-option change: -Env <env> -Decision <its deploy word> -Note '<option=value>'")
            return 2
        if odd and decision:   # an env-option change (no repos[].deploys row): recorded against its own deploy word, which it spends (2026-12-08: dec-set-website-6)
            return _record_env_change(odd, envs, decision, by, note)
        if odd:
            print(f"deploy record: unknown target(s) {', '.join(odd)}: use the repos[].deploys names ({', '.join(known) if known else 'none configured'}); nothing recorded")
            return 2
        t_of = {str(r.get('name')): [d.get('target') for d in _ls(r.get('deploys'))] for r in _repos()}
        pend_mrs = [] if mrs or not osp.exists(pf) else _uniq([m for q in _ls((jsonio.read_json(pf) or {}).get('requests')) for m in _ls(q.get('mrs'))])
        for e in envs:   # no -Mrs: the env's batch = the pending requests this record clears, so intest -Env checks those tasks (opsy 2026-12-10); a guess, never proof of a deploy (mrs)
            em = mrs or [m for m in pend_mrs if e in t_of.get(_repo_of(m), [])]
            log.write_log('deploy-log', 'record', {'target': e, 'mrs': mrs, 'batch': [] if mrs else em, 'by': by, 'note': note})
            if em and not mrs:
                print(f"deploy record {e}: no -Mrs: its {len(em)} requested MR(s) recorded as the batch ({', '.join(em)})")
        params.add_trigger('deploy')
        bg = osp.join(paths.kit_path('background'), paths.slug('bossy.py deploy plan'))
        with contextlib.suppress(OSError):
            os.remove(osp.join(paths.kit_path('deploys'), 'plan-cache.json'))
        r = jsonio.read_json(bg + '.json')
        if not (isinstance(r, dict) and r.get('pid') and proc.pid_alive(int(r['pid']), r.get('start'))):
            for x in ('.json', '.out', '.err'):
                with contextlib.suppress(OSError):
                    os.remove(bg + x)
        done = [_c(m) for m in mrs]
        hit = [str(r.get('name')) for r in _repos() if any(d.get('target') in envs for d in _ls(r.get('deploys')))]
        if osp.exists(pf):
            def ch(p):
                for q in _ls(p.get('requests')):
                    q['mrs'] = [m for m in _ls(q.get('mrs')) if (_c(m) not in done if done else _repo_of(m) not in hit)]
                p['requests'] = [q for q in _ls(p.get('requests')) if _ls(q.get('mrs'))]
            _pend_edit(pf, ch)
        print(f"recorded the deploy of {', '.join(envs)}{f' ({chr(44).join(mrs)})' if mrs else ''}. Next: once pokey.py deployed shows them live, bossy.py deploy intest -Apply")
        return
    repos = _repos()
    targets = _uniq([d['target'] for r in repos for d in _ls(r.get('deploys')) if d.get('target') and not d.get('laneApk') and not _nt(d['target'])])
    if envs:
        targets = [t for t in targets if t in envs]
    t_of = {str(x.get('name')): [d.get('target') for d in _ls(x.get('deploys'))] for x in repos}
    until = None
    fed_of = {}

    def tgt_of(m):
        if m not in fed_of:
            fed_of[m] = mr_deploy_targets(m, repos, fx, until)
        return fed_of[m]
    if action == 'request':
        targets = [t for t in targets if any(t in tgt_of(m) for m in mrs)]
    task_of, cand, idle = {}, {}, 0
    for t in jsonio.read_tracking()['tasks'].values():
        t = t or {}
        done_at = util.parse_at(t.get('doneAt'))
        if t.get('done') and (not done_at or (util.now() - done_at).days > days):
            continue
        acts = sorted(x for x in (util.parse_at(t.get(k)) for k in ('created', 'reopenedAt', 'allMergedAt', 'mergedSeenAt')) if x)
        if not t.get('done') and acts and (util.now() - acts[-1]).days > days:
            idle += 1
            continue
        for m in _ls(t.get('mrs')):
            need = [x for x in t_of.get(_repo_of(m), []) if x in targets]
            if need and not [x for x in need if x not in _ls(t.get('liveOn'))]:
                continue
            task_of[m] = t.get('task')
            cand[m] = 'tracked'

    def stale(q):
        a = util.parse_at(q.get('at'))
        return bool(q.get('at')) and bool(a) and (util.now() - a).days > days
    pend = []
    if osp.exists(pf):
        pend = _ls((jsonio.read_json(pf) or {}).get('requests'))
        if any(stale(q) for q in pend):
            _pend_edit(pf, lambda p: p.__setitem__('requests', [q for q in _ls(p.get('requests')) if not stale(q)]))
            pend = [q for q in pend if not stale(q)]
    for q in pend:
        for m in _ls(q.get('mrs')):
            cand[m] = f"requested by {q.get('run')}"
    for m in mrs:
        cand[m] = f'requested by {run}'
    rows, fail_of = {}, {}

    def rows_of(m):
        return rows.get(m) if m in rows else rows.get(canon_mr(m), [])
    anc = {}
    if fx:
        for m in cand:
            rows[m] = _ls((_mem(fx.get('mrs'), m) or {}).get('rows'))
    elif cand:
        anc = _probe_plan(cand, repos, targets, t_of, days, timeout_sec, json_, rows, fail_of)
    named = [_c(m) for m in mrs]
    dep_mrs = []
    for m in list(cand):
        rp = next((r for r in repos if r.get('name') == _repo_of(m)), {})
        rws = [r for r in rows_of(m) if r and r.get('state') in ('NOT-DEPLOYED', 'MANUAL')]
        if _c(m) in named or not rws:
            continue
        tb = next((r.get('branch') for r in rws if r.get('branch')), None) or (mr_target_branch(m, fx) if fx else mr_tb_memo().get(_c(m)))
        sb = next((r.get('source') for r in rws if r.get('source')), None)
        dbs = [d.get('branch') for d in _ls(rp.get('deploys'))]
        srcs = [b for d in _ls(rp.get('deploys')) for b in _ls(d.get('from')) + _ls(d.get('branch'))]
        if tb and tb in dbs and sb and (host.deploy_mr(rp.get('name'), sb, '') or sb in srcs):
            dep_mrs.append(m)
    for m in dep_mrs:
        cand.pop(m, None)
    if dep_mrs and not json_:
        print(f"deploy plan: {len(dep_mrs)} deploy MR(s) left out (merged into a deploy branch, not work): {', '.join(dep_mrs)}", file=sys.stderr)
    win = util.param('deploy.minIntervalHours') if os.environ.get('KIT_PARAM_DEPLOY_MININTERVALHOURS') else config.setting('deploy.minIntervalHours', util.param('deploy.minIntervalHours'))
    win_scope = str(config.setting('deploy.minIntervalScope', 'repo') or 'repo').lower()

    def win_of(t):
        if isinstance(win, dict):
            v = _mem(win, t)
            return float(v if v is not None else (win.get('default') if win.get('default') is not None else util.fparam('deploy.minIntervalHours')))
        return float(win or 0)
    logged = list(log.read_log(['deploy-log'], datetime.datetime(2000, 1, 1, tzinfo=UTC)))   # read twice: MANUAL rows, then each target's last deploy
    host_err = None
    rec_of = {f"{_c(m)}|{x.get('target')}": 1 for x in logged for m in _ls(x.get('mrs'))}
    feeds = {}

    def feeds_of(m):
        if m not in feeds:
            feeds[m] = mr_deploy_targets(m, repos, fx, None, no_paths=not fx)
        return feeds[m]
    out_plan = []
    from pokey.lib import deployed
    for t in targets:
        batch = []
        for m in list(cand):
            for r in [r for r in rows_of(m) if r.get('target') == t and (r.get('state') == 'NOT-DEPLOYED' or (r.get('state') == 'MANUAL' and not rec_of.get(f'{canon_mr(m)}|{t}')))]:
                if t not in feeds_of(m):
                    continue
                ma = r.get('mergedAt')
                batch.append({'mr': m, 'task': task_of.get(m), 'state': r.get('state'), 'detail': r.get('detail'), 'why': cand[m], 'mrState': str(r.get('mrState') or ''), 'mergedAt': str(ma or '')})
        last, src, last_by, env_at = None, '', {}, None
        for l in [l for l in logged if l.get('target') == t]:
            la = util.parse_at(l.get('at'))
            if not la:
                continue
            if not last or la > last:
                last, src = la, f"kit log ({l.get('by')})"
            if not _ls(l.get('mrs')) and (not env_at or la > env_at):
                env_at = la
            for lr in _uniq([_repo_of(m) for m in _ls(l.get('mrs'))]):
                if not last_by.get(lr) or la > last_by[lr]:
                    last_by[lr] = la
        running = deploy_running(t)
        if fx:
            ci = util.parse_at(_mem(fx.get('lastCi'), t))
            if ci:
                env_at = ci if not env_at or ci > env_at else env_at
                if not last or ci > last:
                    last, src = ci, 'CI'
        else:
            for r in repos:
                for d in [d for d in _ls(r.get('deploys')) if d.get('target') == t and (deployed.deploy_kind(d) != 'ci-job' or (d.get('branch') and d.get('job')))]:
                    ka = {'repo': host.host_project(r['name'], raw=True), 'name': str(r['name'])}
                    try:
                        if deployed.run_deploy_kind(d, 'isRunning', ka):
                            running = True
                        ld = deployed.run_deploy_kind(d, 'lastDeploy', ka) or {}
                        la = util.parse_at(ld.get('at')) if isinstance(ld, dict) else None
                        if la and (not last or la > last):
                            last, src = la, str(ld.get('source') or '')
                        if la and (not last_by.get(r['name']) or la > last_by[r['name']]):
                            last_by[r['name']] = la
                    except Exception as e:
                        host_err = host_err or str(e)
        h = win_of(t)
        if win_scope == 'env' or not batch:
            ref = last
        else:
            rl = []
            for rn in _uniq([_repo_of(b['mr']) for b in batch]):
                x = last_by.get(rn)
                if env_at and (not x or env_at > x):
                    x = env_at
                rl.append(x)
            ref = None if any(x is None for x in rl) else min(rl)
        nxt = ref + datetime.timedelta(hours=h) if ref else None
        mine = [m for m in cand if t in t_of.get(_repo_of(m), [])]
        unk = [f"{m}: {r.get('detail')}" for m in mine for r in rows_of(m) if r and r.get('target') == t and r.get('state') == 'UNKNOWN' and t in feeds_of(m)]
        why = '; '.join(unk) if unk else (fail_of.get(t) if fail_of.get(t) and mine and not any(r and r.get('target') == t for m in mine for r in rows_of(m)) else None)
        trigger = config.deploy_trigger(t)
        status = ('UNKNOWN' if why and not batch else 'NOTHING' if not batch else 'DEPLOYING' if running else 'READY' if trigger != 'ask'
                  else 'WAIT' if nxt and util.now() < nxt else 'ASK')
        out_plan.append({'target': t, 'status': status, 'trigger': trigger, 'last': _hhmm_s(last), 'lastSource': src, 'windowHours': h, 'windowScope': win_scope,
                         'nextAllowed': _hhmm_s(nxt), 'mrs': batch, 'why': why, 'pending': [f"{q.get('run')} {q.get('at')}" for q in pend]})
    if not fx:
        plan_riding(out_plan, repos, decision)
    bm = _uniq([b['mr'] for p in out_plan for b in p['mrs'] if b.get('mr')])
    if bm and (fx or osp.exists(paths.kit_path('scope-log'))):
        if fx:
            sr = _ls(fx.get('scope'))
        else:
            sx = util.kit_cmd('dev', ['scope', '-Mrs', ','.join(bm), '-Json'], timeout=30)   # param-ok: hang bound
            try:
                sr = _ls(json.loads(_json_part(sx.out))) if not sx.code else []
            except ValueError:
                sr = []
        scope_of = {str(s.get('mr')): s for s in sr if isinstance(s, dict) and s.get('mr')}
        for p in out_plan:
            for b in p['mrs']:
                s = scope_of.get(re.sub(r'^.*/', '', str(b.get('mr'))))
                if s:
                    b.update(files=int(s.get('files') or 0), source=_ls(s.get('source')), test=int(s.get('test') or 0), outOfArea=_ls(s.get('outside')), globs=_ls(s.get('globs')))
    if idle:
        print(f'deploy plan: {idle} open task(s) idle over {days} days left out (-Days widens)', file=sys.stderr)
    if action == 'request':
        rq_dir = osp.join(paths.kit_path('agents'), paths.slug(run or 'deploys'))
        os.makedirs(rq_dir, exist_ok=True)
        rq_file = osp.join(rq_dir, 'deploy-request.json')
        jsonio.write_atomic(rq_file, json.dumps(out_plan, indent=2, ensure_ascii=False))
        summ = [{'target': p['target'], 'status': p['status'], 'trigger': p['trigger'], 'mrs': [b['mr'] for b in p['mrs'] if b.get('mr')], 'why': p['why'], 'file': rq_file} for p in out_plan]
        if json_:
            print(json.dumps(summ, indent=2, ensure_ascii=False))
        else:
            for s in summ:
                fail = f": the deploy check failed: {s['why']}" if s['status'] == 'UNKNOWN' else ''
                print(f"DEPLOY {s['target']}: {s['status']}{fail} · {len(s['mrs'])} MR(s){': ' + ', '.join(s['mrs']) if s['mrs'] else ''}")
            print(f'full plan: {rq_file}')
        return
    if json_:
        print(json.dumps(out_plan, indent=2, ensure_ascii=False))
        return
    print(markdown.format_doc('deploy-plan', plan_data(out_plan, host_err)))
    for p in out_plan:
        for x in p.get('riding') or []:
            print(f"RIDING {p['target']} {x['mr']} {'tracked' if x['tracked'] else 'UNTRACKED'}: {x['subject']}")
    if not offline:
        from bossy.lib.deploy_schedule import pattern_lines
        for p in out_plan:
            for x in pattern_lines(p['target']):
                print(x)


def _json_part(s):
    i = min([x for x in (s.find('['), s.find('{')) if x >= 0] or [0])
    return s[i:]


def _probe_plan(cand, repos, targets, t_of, days, timeout_sec, json_, rows, fail_of):
    """The plan's probes: green-job ancestry first, then one pokey deployed per repo slice, side by side, one deadline (rows filled in place)."""
    lim = max(2, timeout_sec)
    t0 = time.time()
    until = t0 + max(lim * 0.9, lim - 10)
    anc = deployed_by_ancestry(list(cand), repos, targets, days, util.now() + datetime.timedelta(seconds=lim / 3))
    for k, v in anc.items():
        km, kt = k.split('|', 1)
        rows.setdefault(km, []).append({'mr': km, 'target': kt, 'state': 'DEPLOYED', 'detail': v})
    grp = {}
    for m in cand:
        need = sorted(set(x for x in t_of.get(_repo_of(m), []) if x in targets and f'{m}|{x}' not in anc))
        if not need:
            continue
        grp.setdefault(f"{_repo_of(m)}|{','.join(need)}", {'t': ','.join(need), 'm': []})['m'].append(m)
    nm = sum(len(g['m']) for g in grp.values())
    per = max(4, -(-nm // 16))
    slices = [{'t': g['t'], 'm': g['m'][i:i + per]} for g in grp.values() for i in range(0, len(g['m']), per)]
    if until - time.time() < lim / 2:
        until = time.time() + lim / 2
    own_beat, keep0 = not os.environ.get('KIT_API_BEAT'), os.environ.get('KIT_PARAM_DEPLOY_KEEPHOURS')
    count = {}
    lock = threading.Lock()

    def on_line(ln):
        if json_ or not re.match(r'^\s*\{', ln):
            return
        x = json.loads(ln)
        with lock:
            count[str(x.get('state'))] = count.get(str(x.get('state')), 0) + 1
        if x.get('state') in ('NOT-MERGED', 'NOT-DEPLOYED'):
            print(f"  {x.get('mr')} @ {x.get('target')}: {x.get('state')} {x.get('detail')}", file=sys.stderr)
    if own_beat:
        os.environ['KIT_API_BEAT'] = f'plan-{os.getpid()}-{time.time_ns()}'
        if not keep0:
            os.environ['KIT_PARAM_DEPLOY_KEEPHOURS'] = str(util.param('deploy.keepHours', None, 'plan'))
    sw = time.time()
    try:
        runs = [(s, Child('pokey', ['deployed', '-Mrs', ','.join(s['m']), '-Target', s['t'], '-Lines', '-Exclude', no_test_rx(), '-TimeoutSec', max(1, int(until - time.time()) - 2)], on_line)) for s in slices]
        if not json_:
            print(f'deploy plan: {len(anc)} MR x env in a green deploy job; probing the rest in {len(runs)} repo run(s) in parallel (max {lim} s each) ...', file=sys.stderr)
        for s, ch in runs:
            fin = ch.wait(max(1.0, until - time.time()))
            txt = '\n'.join(ch.out)
            parsed = [x for x in _rows(ch.out) if x.get('mr')]
            qts = s['t'].split(',')
            fw = None
            if not fin or (parsed and ch.code not in (0, 1)):
                fw = f"pokey.py deployed {f'exit {ch.code}' if fin else f'timed out after {lim} s'} on {s['t']}"
            elif not parsed or ch.code not in (0, 1):
                first = next((l for l in (txt + ''.join(ch.err)).split('\n') if l), '')
                fw = f"pokey.py deployed exit {ch.code} on {s['t']}: {first}"
            if fw:
                for y in qts:
                    fail_of[y] = fw
            parsed = [x for x0 in parsed for x in ([x0] if x0.get('target') in qts else [{'mr': x0['mr'], 'target': y, 'state': x0.get('state'), 'detail': x0.get('detail')} for y in qts])]
            seen = {f"{canon_mr(x['mr'])}|{x['target']}" for x in parsed}
            parsed += [{'mr': m, 'target': y, 'state': 'UNKNOWN', 'detail': f"not checked: {fw or f'no row from pokey.py deployed on {y}'}"} for y in qts for m in s['m'] if f'{canon_mr(m)}|{y}' not in seen]
            for x in parsed:
                rows.setdefault(x['mr'], []).append(x)
                if x.get('branch'):
                    mr_tb_memo()[canon_mr(x['mr'])] = x['branch']
    finally:
        if own_beat:
            import shutil
            shutil.rmtree(osp.join(paths.kit_path('cache'), 'api-memo', os.environ.get('KIT_API_BEAT', '')), ignore_errors=True)
            os.environ.pop('KIT_API_BEAT', None)
            if keep0 is None:
                os.environ.pop('KIT_PARAM_DEPLOY_KEEPHOURS', None)
            else:
                os.environ['KIT_PARAM_DEPLOY_KEEPHOURS'] = keep0
    if timeout_sec == int(util.fparam('deploy.planTimeoutSec')):
        params.add_elapsed('deploy.planTimeoutSec', time.time() - sw)
    if not json_ and slices:
        parts = [f'{k} {v}' for k, v in sorted(count.items())] + ([f'DEPLOYED (green job) {len(anc)}'] if anc else [])
        print(f"deploy plan probes: {' · '.join(parts)}", file=sys.stderr)
    return anc


def plan_data(plan_, host_err):
    """ConvertTo-KitDeployPlanData: the deploy-plan doc's data, values as text."""
    def hm(v):
        t = util.parse_at(v)
        return t.astimezone().strftime('%Y-%m-%d %H:%M') if t else ''
    return {'hostErr': str(host_err or ''), 'plan': [{
        'target': str(p['target']), 'status': str(p['status']), 'trigger': str(p.get('trigger') or ''), 'windowHours': f"{p['windowHours']:g}" if isinstance(p['windowHours'], float) else str(p['windowHours']),
        'why': str(p['why'] or ''), 'lastSource': str(p['lastSource'] or ''), 'nextAt': hm(p['nextAllowed']) if p['status'] == 'WAIT' else '', 'lastAt': hm(p['last']),
        'mrs': [{'mr': str(b['mr']), 'task': str(b.get('task') or ''), 'ms': ' '.join(x for x in (b.get('mrState'), b.get('mergedAt')) if x), 'state': str(b.get('state') or ''),
                 'detail': str(b.get('detail') or ''), 'why': str(b.get('why') or ''), 'files': str(b['files']) if b.get('files') else '', 'nSource': str(len(_ls(b.get('source')))),
                 'test': str(b.get('test') if b.get('test') is not None else ''), 'outOfArea': [str(x) for x in _ls(b.get('outOfArea'))], 'globs': [str(x) for x in _ls(b.get('globs'))]}
                for b in p['mrs']]} for p in plan_]}


# ---- run: each deploys[] row of a target through its kind's deploy verb, on a person's word
def deploy_run(to, repo, mrs, decision, agent):
    """Execute one scheduled deploy run entry."""
    rows = [(r, d) for r in _repos() if not repo or r.get('name') == repo for d in _ls(r.get('deploys')) if str(d.get('target')) == to]
    if not rows:
        print(f"deploy run: no repos[].deploys[] row with target {to}{f' in {repo}' if repo else ''}")
        return 2
    word, chk = '', ['decide', 'check'] + (['-Id', decision] if decision else []) + ['-Gate', 'deploy', '-Item', to]
    if decision or auto_word(to):   # checked here, used only once a target's deploy starts; no id: the standing auto word (a recorded no still wins)
        r = util.kit_cmd('orch', chk + (['-Agent', agent] if agent else []))
        word = ' '.join(r.out.split('\n'))
    if not word.startswith('WORD '):
        print(f"REFUSED deploy run -To {to}: no person's deploy word (decide record -Gate deploy -Item {to}, then -Decision <id>){f': {word}' if word else ''}")
        return 1
    from bossy.lib.deploy_merge import decision_pin
    try:
        pin = decision_pin(decision) or {}
    except ValueError as e:
        print(f'REFUSED deploy run -To {to}: {e}')
        return 1
    from crafty.lib import process_gates
    covers = process_gates.deploy_pin_covers
    out_ = [m for m in mrs if m and not covers(pin, str(m))]
    if pin.get('commit') or out_ or (pin.get('pinned') and not mrs):
        why = f"at {pin['commit']}: deploy merge -Commit" if pin.get('commit') else f"not {', '.join(out_)}" if out_ else 'pass -Mrs <the refs it covers>'
        print(f'REFUSED deploy run -To {to}: word {decision} is pinned ({why})')
        return 1
    from pokey.lib import deployed
    failed = 0
    for r, d in rows:
        kd = deployed.deploy_kind(d)
        cmd_deploy = bool((d.get('command') or {}).get('deploy')) and kd != 'command'
        has = adapters.has_cap('deploy-kind', kd, 'deploy')
        if not has and not cmd_deploy:
            print(f"UNSUPPORTED deploy-kind/{kd}/deploy {r.get('name')} -> {to}: a person deploys ({deployed.run_deploy_kind(d, 'plan')}), then deploy record -Env {to}")
            continue
        rf = osp.join(paths.kit_path('deploys', create=True), f'running-{paths.slug(to)}.json')
        t0 = util.now().astimezone().isoformat()
        jsonio.write_atomic(rf, json.dumps({'pid': os.getpid(), 'start': paths.kit_stamp(), 'kind': kd, 'repo': str(r.get('name'))}))
        try:
            if not has:
                co = str(deployed._cmd(d, 'deploy', {'sha': deployed._head(r, d), 'repo': str(r.get('name')), 'mr': ','.join(mrs)}) or '').strip()
                o = {'id': co or 'command.deploy'}
            else:
                o = deployed.run_deploy_kind(d, 'deploy', {'repo': r, 'env': to, 'mrs': mrs, 'decision': decision}) or {}
        except Exception as e:
            o = {'note': str(e)}
        finally:
            with contextlib.suppress(OSError):
                os.remove(rf)
        o = o if isinstance(o, dict) else {'id': str(o)}
        ref = next((x for x in (o.get('url'), o.get('id')) if x), '')
        note = f" · {o['note']}" if o.get('note') else ''
        failed += not o.get('id')
        print(f"{'DEPLOY' if o.get('id') else 'FAILED'} {r.get('name')} -> {to} ({kd}){f': {ref}' if o.get('id') else ''}{note}")
        if o.get('id') and o.get('id') != 'manual' and agent:   # manual: only waits for a person
            util.kit_cmd('orch', chk + ['-Use', '-Agent', agent])
        if o.get('merged'):   # its branch pipeline deploys: watch confirms the commit live
            print(f"Next: bossy.py deploy watch -Env {to} -Started {r.get('name')}=<merge sha>")
        elif o.get('id') != 'manual':   # no CI run to poll: the schedule item takes this run's own clock
            from bossy.lib.deploy_schedule import mark_run
            try:
                mark_run(to, str(r.get('name')), t0, bool(o.get('id')))
            except (OSError, ValueError, TimeoutError) as e:
                print(f'deploy run: schedule not updated ({e}): deploy watch -Finished {r.get("name")}=success|failed')
    return 1 if failed else 0


# ---- restart: an ssh deploy's services, gated by its busy check right before each restart
def deploy_restart(targets, service='', wait_minutes=20, recheck_seconds=120, ungated=False, agent=''):
    """Restart deployed target service via command.restart, deploy-kind restart, or ssh config (raising if unconfigured)."""
    from pokey.lib import deployed
    for t in targets:
        d = next((d for r in _repos() for d in _ls(r.get('deploys')) if d.get('target') == t), None)
        kd = deployed.deploy_kind(d) if d else None
        cmd_r = (d or {}).get('command', {}) or {}
        if d and kd != 'ssh' and (kd == 'command' or not cmd_r.get('restart')) and adapters.has_cap('deploy-kind', kd, 'restart'):
            err = ''
            try:
                o = deployed.run_deploy_kind(d, 'restart', {'service': service, 'agent': agent})
            except Exception as e:
                o, err = None, str(e)
            if not (isinstance(o, dict) and o.get('skip')):
                if o is None:
                    print(f"FAILED deploy restart {t}: deploy kind {kd} restart {f'failed: {err}' if err else 'gave no answer'}")
                    return 1
                log.write_log('deploy-log', 'restart', {'target': t, 'services': config.split_list([service]), 'gated': False, 'kind': kd})
                print(f'RESTARTED {t} (deploy kind {kd}): {o}')
                continue
        if d and kd != 'ssh' and cmd_r.get('restart'):
            try:
                o = deployed._cmd(d, 'restart', {'service': service})
            except Exception:
                print(f'FAILED deploy restart {t}: command.restart failed')
                return 1
            log.write_log('deploy-log', 'restart', {'target': t, 'services': config.split_list([service]), 'gated': False, 'kind': f'{kd} command.restart'})
            print(f'RESTARTED {t} (deploy kind {kd}, command.restart): {o}')
            continue
        if not ((d or {}).get('ssh') or {}).get('host'):
            print(f"deploy restart: {t} has no repos[].deploys[].ssh (host, key, service) and its kind ({kd or 'none'}) has no restart: restart it by the org's deploy rules")
            return 2
        print(deploy_restart_ssh(t, d, service, wait_minutes, recheck_seconds, ungated))


def deploy_restart_ssh(t, d, service='', wait_minutes=20, recheck_seconds=120, ungated=False):
    """Restart target service over SSH returning serialized output lines (exit 1 refused / failed, 2 usage, 3 host busy)."""
    s = d.get('ssh') or {}
    lines = []

    def end(msg, code):
        print('\n'.join(lines + [msg]))
        sys.exit(code)
    svcs = config.split_list([service or s.get('service') or ''])
    if not svcs:
        end(f'deploy restart: no -Service and no deploys[].ssh.service for {t}', 2)
    from pokey.lib import deployed
    cmd = deployed.ssh_service_cmd
    if not cmd(s, 'restart', 'x'):
        end(f'REFUSED deploy restart {t}: deploys[].ssh has no manager (systemd | docker | pm2) or restartCmd: set one; nothing restarted', 1)
    if not s.get('busy') and not ungated:
        end(f"REFUSED deploy restart {t}: no deploys[].ssh.busy (a shell command that prints live work on the host, e.g. running agent turns): set it, or -Ungated when nothing on {s.get('host')} can be cut; nothing restarted", 1)
    end_at = time.time() + wait_minutes * 60
    done, busy_said = [], None
    sec, key = int(util.fparam('deploy.sshTimeoutSec') or 30), deployed.ssh_key(s)
    sq = deployed.sq
    for _try in range(int(wait_minutes * 60 / max(1, recheck_seconds)) + 2):   # the REFUSED check below ends it first
        left = [v for v in svcs if v not in done]
        su = "'sudo -n'" if deployed.ssh_sudo(s) else ''
        sh = [f'SU={su}']
        for v in left:
            if s.get('busy'):
                sh.append(f"B=$(sh -c {sq(s['busy'])} </dev/null 2>/dev/null); if [ -n \"$B\" ]; then echo BUSY=1; printf '%s\\n' \"$B\" | head -n 5 | sed 's/^/LIVE=/'; exit 0; fi")
            st = cmd(s, 'status', v)
            sh.append(f"$SU {cmd(s, 'restart', v)}; R=$?; echo \"DONE={v} $R\"; echo \"ACTIVE={v} {f'$({st} 2>/dev/null)' if st else ''}\"; [ $R -eq 0 ] || exit 0")
        sh.append('echo END=1')
        b64 = base64.b64encode('\n'.join(sh).encode('utf-8')).decode()
        args = (['-i', key] if key else []) + ['-o', 'BatchMode=yes', '-o', f'ConnectTimeout={min(15, sec)}', '-o', 'StrictHostKeyChecking=accept-new', s.get('host'), f'echo {b64} | base64 -d | bash']
        got = deployed.bounded_ssh(args, sec + 120)
        got = got if isinstance(got, list) else str(got or '').splitlines()
        for x in [l for l in got if l.startswith('DONE=')]:
            nm, _, rc = x[5:].partition(' ')
            if rc.strip() != '0':
                mgr = next(x for x in (str(s.get('manager') or ''), str(config.setting('deploy.ssh.manager', '') or ''), 'custom') if x).lower()
                end(f"FAILED deploy restart {t}: {mgr} restart {nm} exit {rc} on {s.get('host')}{f' (restarted before: {chr(44).join(done)})' if done else ''}", 1)
            done.append(nm)
        act = [l[7:] for l in got if l.startswith('ACTIVE=')]
        if 'END=1' in got:
            log.write_log('deploy-log', 'restart', {'target': t, 'services': svcs, 'gated': not ungated})
            lines.append(f"RESTARTED {t}: {', '.join(svcs)} on {s.get('host')} ({'; '.join(act)}){' (ungated)' if ungated else ''}")
            return '\n'.join(lines)
        if 'BUSY=1' not in got:
            end(f"UNKNOWN deploy restart {t}: no answer from {s.get('host')} (ssh failed or timed out){f'; restarted: {chr(44).join(done)}' if done else ''}; restart state unknown: check the services on the host before a retry", 1)
        live = ' | '.join(l[5:] for l in got if l.startswith('LIVE='))
        if time.time() + recheck_seconds > end_at:
            nd = ', '.join(v for v in svcs if v not in done)
            end(f"NOT RUN deploy restart {t}: live work on {s.get('host')} after {wait_minutes} min ({live}); {f'restarted: {chr(44).join(done)}, not: ' if done else 'not restarted: '}{nd} (bossy.py decide ask)", 3)
        if live != busy_said:
            msg = f"BUSY {t}: live work on {s.get('host')} ({live}): re-check every {recheck_seconds} s (until {time.strftime('%H:%M', time.localtime(end_at))})"
            lines.append(msg)
            print(msg, file=sys.stderr)
        busy_said = live
        time.sleep(recheck_seconds)
    end(f"NOT RUN deploy restart {t}: live work on {s.get('host')} after {wait_minutes} min; not restarted: {', '.join(v for v in svcs if v not in done)} (bossy.py decide ask)", 3)


# ---- supervise: inTest moves, the cached plan, deploy words
def auto_word(t):
    """True when deploy.triggers gives <t> the standing auto word: a test target by its resolved trigger, a production one only under its own
    exact key (a group or repo key never covers production: a person's word)."""
    tgs = config.setting('deploy.triggers', None)
    own = isinstance(tgs, dict) and str(tgs.get(t) or '').lower() == 'auto'
    return config.deploy_trigger(t) == 'auto' and (own or not _nt(t))


def auto_due(plan_, at, prev=None):
    """[{target, mrs, branch, since, how}] of READY plan targets with the auto word, never one only a person deploys (2026-12-10: merged work sat undeployed for hours, nothing
    spawned opsy); since: the oldest merge, else the previous plan's since, else <at>."""
    old = {x.get('target'): x.get('since') for x in _ls((prev or {}).get('autoDue')) if isinstance(x, dict)}
    out = []
    for p in [p for p in plan_ if p.get('status') == 'READY' and p.get('target') and _ls(p.get('mrs')) and auto_word(p['target'])]:
        t, rn = p['target'], {_repo_of(b.get('mr')) for b in _ls(p.get('mrs')) if b.get('mr')}
        br = _uniq([(_ls(d.get('from')) or [r.get('target') or ''])[0] for r in _repos() if r.get('name') in rn for d in _ls(r.get('deploys'))
                    if isinstance(d, dict) and d.get('target') == t])
        ms = sorted((util.parse_at(b.get('mergedAt')).timestamp(), str(b['mergedAt'])) for b in _ls(p.get('mrs')) if util.parse_at(b.get('mergedAt')))
        from pokey.lib import deployed   # the row's own deploy verb: a merge-deployed row has no deploy run (12-11 signal)
        from bossy.lib.deploy_schedule import manual_why
        rows = [(r, d) for r in _repos() if r.get('name') in rn for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target') == t]
        if rows and all(manual_why(d) for _, d in rows):
            continue   # only a person deploys it (deploy schedule's same test): opsy has nothing to run (12-11: deploy run refused, the flag stayed)
        how = _uniq([deployed.run_deploy_kind(d, 'plan', {'repo': r, 'env': t}) or '' for r, d in rows])
        out.append({'target': t, 'mrs': len(_ls(p.get('riding'))) or len(_ls(p.get('mrs'))), 'branch': ', '.join(b for b in br if b) or 'its source branch',
                    'since': ms[0][1] if ms else old.get(t) or at, 'how': '; '.join(h for h in how if h)})
    return out


def proceed_word(answer, question=''):
    """True for a 'no ...' that means go: no problem / worries / issue / objection, don't wait; a bare 'no need' / 'no wait' only when
    the question asks to wait or hold (dec-staging-wait); a negation after the phrase keeps it a no."""
    a = str(answer or '').strip()
    m = re.match(r"(?i)^\W*(?:no (?:problems?|worries|issues?|objections?)\b|(?:no need to|do not|d[o]?n['’]?t) wait\b|(no need|no wait)\b(?!\s+(?:to|for)\b))", a)
    if not m or (m.group(1) and not re.search(r'(?i)\b(wait|hold)\b', str(question or ''))):
        return False
    return not re.search(r"(?i)\b(but|except|however|hold|held|keep|until|tomorrow|later|not|do not|d[o]?n['’]?t|never|stop|leave|cancel)\b", a[m.end():])


def deploy_word_kind(answer, question=''):
    """Classify deploy decision response word -> wait | no | noAll | yes | unclear."""
    a = str(answer or '').strip()
    aw = config.setting('deploy.answerWords', None)
    for k in ('noAll', 'no', 'wait', 'yes'):
        rx = '|'.join(re.escape(str(x)) for x in _ls(_mem(aw, k)))
        if rx and re.match(f'(?i)^({rx})(?=\\W|$)', a):
            return k
    if proceed_word(a, question):
        return 'yes'
    if re.match(r'(?i)^(wait|later|retry|not yet)\b', a) or (not re.match(r'(?i)^(no|nope|nah)\b', a) and re.search(r'(?i)\b(tomorrow|tonight|later today)\b', a)):
        return 'wait'
    no = re.match(r"(?i)^(no|nope|nah|d[o]?n['’]?t|do not|never|skip|hold|held|not now|stop)\b", a) or \
        re.search(r"(?i)\b(keep|keeps|stays?|remains?|leave)\b[^.;]*\b(held|on hold)\b|\b(no|never|d[o]?n['’]?t|do not)\s+deploy|\b(hold|held)\s+(all|every|any)\b", a)
    if no:
        return 'noAll' if re.search(r"(?i)\b(all|any|every|never|until)\b|\b(keep|keeps|stays?|remains?|leave)\b[^.;]*\bheld\b", a) else 'no'
    if re.match(r'(?i)^(yes|y|sure|proceed|please|confirmed?|ok|okay|go|approved?|deploy)\b', a):
        return 'yes'
    return 'unclear'


def deploy_run_records():
    """List non-args launch records matching deploy tracking with their run names."""
    out = []
    for r in util.read_json_files(paths.kit_path('launches')):
        if osp.basename(str(r.get('_file'))).startswith('args-'):
            continue
        rn = r.get('run') or (r['args'].get('run') if isinstance(r.get('args'), dict) else None)
        if rn:
            r['run'] = str(rn)
            out.append(r)
    return out


def deploy_condition(answer):
    """Parse conditional deploy trigger clause ('until run <r> done' / 'until tasks <ids> merged' / 'until <phrase> is merged')."""
    a = str(answer or '')
    m = re.search(r'(?i)\buntil\s+run\s+(?P<r>[\w.-]+)\s+(is\s+)?(done|finished|ended|merged)\b', a)
    if m:
        return {'kind': 'run', 'id': m['r'], 'text': f"run {m['r']} done"}
    m = re.search(r'(?i)\buntil\s+tasks?\s+(?P<k>[\w-]+(\s*,\s*[\w-]+)*)\s+(is\s+|are\s+)?merged\b', a)
    if m:
        ks = config.split_list([m['k']])
        return {'kind': 'tasks', 'keys': ks, 'text': f"tasks {', '.join(ks)} merged"}
    m = re.search(r'(?i)\buntil\s+(all\s+of\s+)?(the\s+)?(?P<p>[\w .-]+?)\s+(is\s+|are\s+)?(merged|done|finished)\b', a)
    if not m:
        return None
    want = re.sub(r'[^A-Za-z0-9]', '', m['p']).lower()
    if not want:
        return None
    rn = _uniq([r['run'] for r in deploy_run_records() if re.sub(r'[^A-Za-z0-9]', '', r['run']).lower() == want])
    if len(rn) == 1:
        return {'kind': 'run', 'id': rn[0], 'text': f'run {rn[0]} done'}


def deploy_condition_met(cond):
    """Evaluate whether a parsed deploy wait condition is satisfied."""
    if cond['kind'] == 'run':
        newest = {}
        for r in [r for r in deploy_run_records() if r['run'] == cond['id']]:
            k = osp.basename(str(r.get('script')))
            if k not in newest or (util.parse_at(r.get('at')) or datetime.datetime.min.replace(tzinfo=UTC)) >= (util.parse_at(newest[k].get('at')) or datetime.datetime.min.replace(tzinfo=UTC)):
                newest[k] = r
        return bool(newest) and all(r.get('completed') for r in newest.values())
    tks = list(jsonio.read_tracking()['tasks'].values())
    for k in cond.get('keys') or []:
        tk = next((t for t in tks if t and (str(t.get('task')) == k or str(t.get('key')) == k)), None)
        if not (tk and (tk.get('allMergedAt') or tk.get('done'))):
            return False
    return True


def _sid(d):
    m = re.match(r'^(?:dec|envfix)-(.+)$', str(d.get('id') or ''))
    return m.group(1) if m else str(d.get('id') or '').split('-')[-1]


def deploy_holds(cache, cache_file='', now=None, fold=False):
    """Resolve active deploy hold states per environment -> env -> {target, state, sid, text, ...}."""
    now = now or util.now()
    hold = {}
    if not cache:
        return hold
    tgs = _uniq([str(x).split(':', 1)[0].strip() for x in _ls(cache.get('ask'))] + [re.sub(r'\s*\(\d+ MR\(s\)\)$', '', str(x)) for x in _ls(cache.get('ready'))])
    tgs = [t for t in tgs if t]
    if not tgs:
        return hold

    def at_of(d):
        return util.parse_at(d.get('answeredAt')) or now
    wd = util.fparam('deploy.wordsDays')
    words = {}
    dl = list(log.read_log(['decisions-log'], now - datetime.timedelta(days=wd)))   # a generator: two passes below
    gone = {d.get('id') for d in dl if d.get('event') == 'withdrawn'}   # decide withdraw: the word is no word any more
    rows = [d for d in dl if d.get('event') == 'answered' and d.get('gate') == 'deploy' and d.get('kind') != 'envfix' and str(d.get('answer') or '').strip() and d.get('id') not in gone]
    for d in sorted(rows, key=at_of):
        for t in config.split_list([str(d.get('item') or '')]):
            words.setdefault(t, []).append(d)
    cfg_hold = config.split_list(_ls(config.setting('deploy.hold', [])))

    def wait_of(t, d):
        ans, at = str(d.get('answer') or '').strip(), at_of(d)
        m = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', ans)
        if m:
            la = at.astimezone()
            rt = la.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
            retry = rt + datetime.timedelta(days=1) if rt <= la else rt
        else:
            retry = at + datetime.timedelta(minutes=util.fparam('deploy.waitRetryMinutes'))
        why = 'host busy' if re.search(r'(?i)\bbusy\b', f"{d.get('question')} {ans}") else f"wait ({d.get('by')})"
        return {'target': t, 'state': 'waiting' if now < retry else 'due', 'sid': _sid(d), 'why': why, 'retry': retry, 'text': f'{t} waiting: {why}, retry {util.hhmm(retry)} ({_sid(d)})'}
    dirty, used = False, None
    covers = None
    from crafty.lib import process_gates
    for t in tgs:
        if t in cfg_hold:
            hold[t] = {'target': t, 'state': 'held', 'sid': 'deploy.hold', 'new': [], 'text': f'{t} held by config: deploy.hold'}
            continue
        ws = words.get(t) or []
        if not ws:
            continue
        d = ws[-1]
        sid, kind = _sid(d), deploy_word_kind(d.get('answer'), d.get('question'))
        cond = deploy_condition(d.get('answer')) if kind in ('wait', 'no', 'noAll') else None
        if cond:
            asked_id = str(_mem(cache.get('condAsked'), t) or '')
            met = deploy_condition_met(cond)
            st = 'until' if not met else 'asked' if asked_id == str(d.get('id')) else 'met'
            if st == 'met' and fold:
                cache.setdefault('condAsked', {})[t] = str(d.get('id'))
                dirty = True
            hold[t] = {'target': t, 'state': st, 'sid': sid, 'why': cond['text'], 'text': f"{t} condition met: {cond['text']} ({sid}), owner asked" if met else f"{t} held until {cond['text']} ({sid})"}
            continue
        if kind == 'wait':
            hold[t] = wait_of(t, d)
        elif kind == 'yes':
            if used is None:
                used = process_gates.used_words(now - datetime.timedelta(days=wd))
            if str(d.get('id')) in used:
                ub = used[str(d.get('id'))]
                if ub and any(str(b.get('agent')) == ub and b.get('status') != 'left' for b in util.read_json_files(paths.kit_path('board'))):
                    hold[t] = {'target': t, 'state': 'held', 'sid': sid, 'new': [], 'text': f'{t} deploying: word {sid} used by {ub}'}
                continue
            w = [x for x in ws if deploy_word_kind(x.get('answer'), x.get('question')) == 'wait' and (now - at_of(x)).total_seconds() / 3600 < util.fparam('deploy.waitWordHours')]
            pin = process_gates.deploy_word_pin(d) or {}
            covers = covers or process_gates.deploy_pin_covers
            mrs = _ls(_mem(cache.get('mrsOf'), t))
            cov = [m for m in mrs if covers(pin, str(m))]
            out_ = [m for m in mrs if str(m) not in cov]
            if pin.get('pinned') and mrs and not cov:
                continue
            hold[t] = wait_of(t, w[-1]) if w else {'target': t, 'state': 'go', 'sid': sid, 'by': d.get('by'), 'pin': pin, 'cov': cov, 'out': out_, 'text': f'{t} approved: {sid}'}
        elif kind in ('no', 'noAll'):
            by = d.get('by') or 'owner'
            if kind == 'noAll':
                hold[t] = {'target': t, 'state': 'held', 'sid': sid, 'new': [], 'text': f'{t} held by {by}: {sid}'}
                continue
            known = isinstance(cache.get('mrsOf'), dict) and t in cache['mrsOf']
            mrs = _ls(_mem(cache.get('mrsOf'), t))
            snap = _mem(cache.get('held'), t)
            mine = bool(snap) and str(snap.get('id')) == str(d.get('id'))
            cov = [canon_mr(str(m)) for m in _ls(d.get('mrs')) + (_ls(snap.get('mrs')) if mine else (mrs if not _ls(d.get('mrs')) else []))]
            new = [m for m in mrs if canon_mr(str(m)) not in cov]
            if known and ((not mine and not _ls(d.get('mrs'))) or (fold and new)):
                cache.setdefault('held', {})[t] = {'id': str(d.get('id')), 'mrs': _uniq(cov + [canon_mr(str(m)) for m in new])}
                dirty = True
            hold[t] = {'target': t, 'state': 'ask' if new else 'held', 'sid': sid, 'new': new, 'text': f'{t} held by {by}: {sid}'}
    if dirty and cache_file:
        jsonio.write_atomic(cache_file, json.dumps(cache, indent=2, ensure_ascii=False, default=str))
    return hold


_HEADS = {}


def deploy_heads(names):
    """Fetch deploy branch tip SHAs per repo via parallel `git ls-remote`, returning None if unreachable."""
    runs = {}
    for n in _uniq([n for n in names if n and n not in _HEADS]):
        _HEADS[n] = None
        rp = next((r for r in _repos() if r.get('name') == n), {})
        bs = sorted(set(str(d.get('branch')) for d in _ls(rp.get('deploys')) if d.get('branch')))
        if bs and rp.get('checkout') and osp.exists(rp['checkout']):
            try:
                runs[n] = subprocess.Popen(['git', '-C', str(rp['checkout']), 'ls-remote', 'origin'] + [f'refs/heads/{b}' for b in bs],
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace')
            except OSError:
                pass
    for n, p in runs.items():
        try:
            o, _ = p.communicate(timeout=20)   # param-ok: hang bound
        except subprocess.TimeoutExpired:
            proc.kill_tree(p.pid)
            continue
        if not p.returncode and o.strip():
            _HEADS[n] = ';'.join(sorted(l for l in o.splitlines() if l))
    return _HEADS


def deploy_rows_settled(rows):
    """Return True if all deploy rows for an MR are live, N/A, or absent from deploy branch."""
    return bool(rows) and not [r for r in rows if r.get('state') not in ('DEPLOYED', 'N/A') and not (r.get('state') == 'NOT-DEPLOYED' and re.match(r'^not on .* yet$', str(r.get('detail') or '')))]


def supervise_flags_deploys(auto_fix=False, sw=None):
    """Collect deploy-related supervise flags ({level, what, action}) and info lines."""
    now = util.now()
    within = sw.within if sw else (lambda n: True)
    bounded = sw.bounded if sw else (lambda skill, a: util.kit_cmd(skill, a).out.splitlines())
    stamp = lambda: paths.kit_stamp('stored', now)
    res, holds, qa_by_task = [], None, None

    def flag(level, what, action):
        res.append({'level': level, 'what': what, 'action': action})
    from crafty.lib import process_gates
    if auto_fix:
        for o in list(jsonio.read_tracking()['tasks'].values()):
            o = o or {}
            if not within('deploy checks'):
                break
            done_t = util.parse_at(o.get('doneAt'))
            if not o.get('done') or not done_t or (now - done_t).days > util.fparam('deploy.doneLookbackDays'):
                continue

            def after(r):
                if r == 'closed':
                    return True
                rs = qa_run_start(r)
                return rs is not None and rs >= done_t
            if any(after(str(x)) for x in _ls(o.get('qaCovered'))):
                continue
            lc = util.parse_at(o.get('liveCheckedAt'))
            if lc and (now - lc).total_seconds() / 60 < (60 if _ls(o.get('liveOn')) else 10):
                continue
            if qa_by_task is None:
                qa_by_task = {}
                for rf in process_gates.qa_run_files('run.json'):
                    rf = str(rf)
                    j = jsonio.read_json(rf) or {}
                    ids = [str(s.get('id')) for it in _ls(j.get('items')) if isinstance(it, dict) for s in _ls(it.get('subtasks')) if isinstance(s, dict)] + [str((j.get('tracker') or {}).get('parent') or '')]
                    for q in _uniq([x for x in ids if x and x != 'None']):
                        qa_by_task.setdefault(q, []).append(osp.basename(osp.dirname(rf)))
            covered = [x for x in qa_by_task.get(str(o.get('task')), []) if x and after(x)]
            if covered:
                jsonio.set_task_fields(o['task'], {'qaCovered': covered})
                continue
            rns = sorted(set(_c(str(m)).split('!', 1)[0] for m in _ls(o.get('mrs')) if m))
            hs = deploy_heads(rns)
            hk = f"{','.join(sorted(_ls(o.get('mrs'))))}|{'|'.join(f'{r}={hs[r]}' for r in rns)}" if rns and all(hs.get(r) for r in rns) else None
            if hk and o.get('liveSettled') and o.get('liveHeads') == hk:
                jsonio.set_task_fields(o['task'], {'liveCheckedAt': stamp()})
                continue
            raw = bounded('pokey', ['deployed', '-Mrs', ','.join(_ls(o.get('mrs'))), '-Json'])
            txt = '\n'.join(raw).strip()
            if not re.match(r'^[\[{]', txt):
                for w in [l for l in raw if l.startswith('WATCH ')]:
                    flag('WATCH', f"deployed check {o.get('task')}: {w[6:]}", 'Supervise checks it again next round.')
                continue
            try:
                rows = json.loads(txt)
            except ValueError:
                continue
            rows = rows if isinstance(rows, list) else [rows]
            lca = stamp()
            live = [t for t in _uniq([r.get('target') for r in rows if r.get('target')])
                    if not [r for r in rows if r.get('target') == t and r.get('state') not in ('DEPLOYED', 'N/A')]
                    and [r for r in rows if r.get('target') == t and r.get('state') == 'DEPLOYED'] and len(_ls(o.get('mrs'))) == len([r for r in rows if r.get('target') == t])]
            new = [t for t in live if t not in _ls(o.get('liveOn'))]
            fields = {'liveCheckedAt': lca, 'liveHeads': o.get('livePending'), 'liveSettled': bool(o.get('livePending') and deploy_rows_settled(rows)), 'livePending': hk}
            if new:
                fields['liveOn'] = _uniq(_ls(o.get('liveOn')) + new)
            jsonio.set_task_fields(o['task'], fields)
            if new:
                try:
                    st = (tracker.get_task(o['task']) or {}).get('status') or ''
                except Exception:
                    st = ''
                if tracker.status_is(st, 'closed'):
                    jsonio.set_task_fields(o['task'], {'qaCovered': ['closed']})
                    continue
                jsonio.set_task_fields(o['task'], {'inTestDue': stamp()})
        due_h = util.fparam('deploy.inTestDueHours')
        due = sorted(t.get('task') for t in jsonio.read_tracking()['tasks'].values() if t and t.get('inTestDue') and (now - util.parse_at(t['inTestDue'])).total_seconds() / 3600 < due_h)
        swf = osp.join(paths.kit_path('deploys', create=True), 'intest-sweep.json')
        swj = jsonio.read_json(swf) or {}
        age_of = lambda k: (now - (util.parse_at(swj.get(k)) or datetime.datetime.min.replace(tzinfo=UTC))).total_seconds() / 60
        ob = util.fparam('deploy.opsyBeatMinutes')
        opsy = [b for b in util.read_json_files(paths.kit_path('board')) if (b.get('type') == 'opsy' or str(b.get('agent') or '').startswith('opsy')) and b.get('status') != 'left'
                and util.holder_alive(b) is not False and (not b.get('beat') or util.minutes_since(b['beat'], now) < ob)]
        lines, k = [], ''   # one intest job per round (supervise runs it detached under one job name)
        from _kit import steps
        off = opsy or not steps.step_on('steps.deploy.intestSweep')   # a live opsy, or the sweep leaf off: opsy's own inTest move only
        if not off and age_of('at') >= util.fparam('deploy.inTestSweepMinutes'):   # every task; due ones stay due
            k, a = 'at', []
        elif not off and due and age_of('dueAt') >= util.fparam('deploy.inTestRetryMinutes'):   # by name: the sweep's cursor may hold them as checked
            k, a = 'dueAt', ['-Task', ','.join(due)]
        if k:
            swj[k] = stamp()
            jsonio.write_atomic(swf, json.dumps(swj))
            lines = bounded('bossy', ['deploy', 'intest', '-Apply', *a])
        named = {ln.split()[1] for ln in lines if re.match(r'^(MARKED|MARK|KEPT|HELD|SKIP|LIVE|GONE|STALE)\s+\S+', ln)}
        waiting = {ln.split()[1] for ln in lines if re.match(r'^(WAIT\s+\S+|SKIP\s+\S+\s+not checked)', ln)}
        for t1 in due:
            if t1 in named and t1 not in waiting:   # an outcome that names it; not live yet: due until deploy.inTestDueHours
                jsonio.set_task_fields(t1, {'inTestDue': None})
        for l2 in lines:
            if l2.startswith('WATCH '):
                flag('WATCH', f'deploy intest: {l2[6:]}', 'Supervise runs it again next round.')
                continue
            m = re.match(r'^HELD\s+(?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:   # never moved on its own: said each round (a list with no inTest status: task_items.scope_watch MISSING ROLE)
                flag('WATCH', f"ON HOLD {m['t']}: {m['w']}", 'A person moves it; deploy intest moves it to in test once every MR and open subtask is live.')
                continue
            m = re.match(r'^MARKED\s+(?P<t>\S+)\s+in test \((?P<l>[^|]*?)\)\s*(\||$)', l2)
            if m:
                flag('INFO', f"auto-fixed: FIXED {m['t']}: -> in test, every MR live ({m['l']})", 'Tracker set to inTest; nothing to do.')
                continue
            m = re.match(r'^STALE (?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:
                flag('ACT', f"FIX DEPLOYED, STATUS STALE {m['t']}: {m['w']}", f"python -X utf8 bossy.py deploy intest -Apply -Task {m['t']}; still kept: python -X utf8 crafty.py tracker status {m['t']} inTest")
                continue
            m = re.match(r'^ERROR (?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:
                jsonio.set_task_fields(m['t'], {'inTestDue': stamp()})
                live = m['w'].startswith('could not set status')   # the probe passed; a tracker read error proves nothing
                flag('ACT' if live else 'WATCH', f"{'LIVE NOT IN TEST' if live else 'STATUS'} {m['t']}: {'every MR live, still promoted: ' if live else ''}{m['w']}",
                     f"python -X utf8 bossy.py deploy intest -Apply -Task {m['t']} (supervise retries next round)")
                continue
            m = re.match(r'^LIVE\s+(?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:
                flag('ACT', f"LIVE NOT IN TEST {m['t']}: {m['w']}", f"python -X utf8 crafty.py tracker status {m['t']} promoted (its promote moves it to inTest: every MR is live); "
                                                                   f"still kept: python -X utf8 bossy.py deploy intest -Apply -Task {m['t']}")
                continue
            m = re.match(r'^WAIT\s+(?P<t>\S+)\s+(?P<w>[^|]*(not checked|timed out|UNKNOWN)[^|]*?)\s*(\||$)', l2)
            if m:
                flag('WATCH', f"STATUS {m['t']}: deployed state unknown: {m['w']}", 'Supervise checks it again next round; still unknown: python -X utf8 bossy.py deploy intest -Task <id> shows the probe (opsy kind status).')
    pc = osp.join(paths.kit_path('deploys', create=True), 'plan-cache.json')
    if within('deploy plan'):
        cache = jsonio.read_json(pc) if osp.exists(pc) else None
        plan_, asked, out_, from_ = None, None, [], None
        if not cache or util.minutes_since(cache.get('at'), now) is None or util.minutes_since(cache.get('at'), now) >= util.fparam('deploy.planCacheMinutes'):
            from_, asked = (cache or {}).get('asked'), stamp()
            out_ = bounded('bossy', ['deploy', 'plan', '-Json', '-TimeoutSec', int(util.fparam('deploy.planTimeoutSec'))])
            txt = '\n'.join(out_).strip()
            if re.match(r'^[\[{]', txt):
                try:
                    plan_ = [p for p in (json.loads(txt) if txt.startswith('[') else [json.loads(txt)]) if p]
                except ValueError:
                    plan_ = None
            if plan_ is None:
                for w in [l for l in out_ if l.startswith('WATCH ')]:
                    flag('WATCH', f'deploy plan: {w[6:]}', 'Kept the last good plan; supervise plans again next round.')
        if plan_ is not None:
            ra = [p for p in plan_ if p.get('status') in ('READY', 'ASK') and p.get('target')]
            cache = {'at': from_ or stamp(), 'ready': [f"{p['target']} ({len(_ls(p.get('mrs')))} MR(s))" for p in ra],
                     'ask': [f"{p['target']}: {len(_ls(p.get('mrs')))} MR(s) ({', '.join(b.get('mr') for b in _ls(p.get('mrs')))})" for p in plan_ if p.get('status') == 'ASK' and p.get('target') and _ls(p.get('mrs'))],
                     'mrsOf': {p['target']: [b.get('mr') for b in _ls(p.get('mrs'))] for p in ra}, 'autoDue': auto_due(plan_, from_ or stamp(), cache), 'held': (cache or {}).get('held'), 'condAsked': (cache or {}).get('condAsked'),
                     'outOfArea': _uniq([f"{b.get('mr')} ({len(_ls(b.get('outOfArea')))} file(s) outside its area)" for p in plan_ for b in _ls(p.get('mrs')) if _ls(b.get('outOfArea'))])}
        if asked and cache and plan_ is None and cache.get('asked') and not [l for l in out_ if l.startswith('WATCH ')]:
            asked = None
        if asked and cache:
            cache['asked'] = asked
            jsonio.write_atomic(pc, json.dumps(cache, indent=2, ensure_ascii=False))
        ask_age = int(util.minutes_since(cache.get('at'), now) or 0) if cache else 0
        ask_stale = f' (plan {ask_age} min old, refresh pending: plan again before asking)' if ask_age >= 60 else ''
        holds = deploy_holds(cache, pc, now, fold=auto_fix)
        for a in [a for a in _ls((cache or {}).get('ask')) if str(a).strip() and config.deploy_trigger(str(a).split(':', 1)[0].strip()) == 'ask']:
            h = holds.get(str(a).split(':', 1)[0].strip()) or {}
            stt = h.get('state')
            if stt in ('held', 'waiting', 'until', 'met', 'asked'):
                continue
            if stt == 'due':
                flag('ACT', f"DEPLOY RETRY {h['target']}: {h['why']}, wait {h['sid']} due since {util.hhmm(h['retry'])}",
                     f"Deploy {h['target']} again per its deploy rules (the busy check runs first); still busy: a new wait with its retry time (decide record -Gate deploy -Item {h['target']} -Answer 'wait: retry HH:mm').")
                continue
            if stt == 'go':
                pn = h.get('pin') or {}
                if pn.get('commit') and not _ls(pn.get('mrs')):
                    pt = f" pinned at {pn['commit']}: only MRs at or before it{f', never ' + ', '.join(h['out']) if h.get('out') else ''}, later ones need a new yes;"
                elif pn.get('pinned'):
                    pt = f" pinned{f' at ' + pn['commit'] if pn.get('commit') else ''}: covers {len(h.get('cov') or [])} MR(s) ({', '.join(h.get('cov') or [])}){'; not covered, a new yes: ' + ', '.join(h['out']) if h.get('out') else ''}"
                else:
                    pt = f", {str(a).split(':', 1)[1].strip() if ':' in str(a) else ''}"
                flag('ACT', f"DEPLOY GO {h['target']}: approved ({h['sid']}, {h.get('by')}){pt} not deployed",
                     f"Deploy {h['target']} now with that decision (opsy, bossy E5){f', deploy merge -Commit ' + pn['commit'] if pn.get('commit') else ''}{', only the MRs it covers' if pn.get('pinned') else ''}; no ask.")
                continue
            flag('ACT', f"DEPLOY ASK {a} merged, not deployed, window open{f' (new since hold ' + h['sid'] + ': ' + ', '.join(h['new']) + ')' if stt == 'ask' else ''}{ask_stale}",
                 'python -X utf8 bossy.py deploy plan: show the batch, ask the owner ONCE for this env; their yes: decide record -Gate deploy -Item <env> -Source askuser, its id to opsy; after the deploy: deploy record -Env <target> -Mrs <refs>, then deploy intest -Apply.')
        for h in [h for h in holds.values() if h.get('state') == 'met']:
            flag('ACT', f"DEPLOY ASK {h['target']}: {h['why']} (wait {h['sid']}), merged, not deployed",
                 'python -X utf8 bossy.py deploy plan: show the batch, ask the owner ONCE for this env; their yes: decide record -Gate deploy -Item <env> -Source askuser, its id to opsy.')
        for d in [x for x in _ls((cache or {}).get('autoDue')) if isinstance(x, dict)]:
            lag = util.minutes_since(d.get('since'), now)
            if lag is None or lag < util.fparam('deploy.autoDueMinutes') or (holds.get(d.get('target')) or {}).get('state') not in (None, 'go', 'due'):
                continue   # an owner's no / wait / hold outranks the auto word (decide check)
            flag('ACT', f"AUTO DEPLOY DUE {d['target']}: {d.get('mrs')} merged MR(s) on {d.get('branch')} not deployed for {round(lag)} min",
                 f"Spawn opsy (kind deploy, trigger auto: the deploy.triggers standing word, no ask; {d.get('how') or 'deploy run -To ' + d['target']}, without -Decision) "
                 f"unless one is on the board for it; its deploy record clears this.")
    pcd = jsonio.read_json(pc) if osp.exists(pc) else None
    if holds is None:
        holds = deploy_holds(pcd, pc, now)
    pcd = pcd or {}
    age = int(util.minutes_since(pcd.get('at'), now) or 0) if pcd.get('at') else 0
    stale = f'; plan {age} min old, refresh pending' if age >= 60 else ''
    oa = [x for x in _ls(pcd.get('outOfArea')) if x]
    if oa:
        res.append({'info': f"deploy batch has OUT-OF-AREA MR(s): {', '.join(oa)} (bossy.py deploy plan lists the files; tell the owner before any deploy <env>)"})
    auto_t = {d.get('target') for d in _ls(pcd.get('autoDue')) if isinstance(d, dict)}
    for r in _ls(pcd.get('ready')):
        h = holds.get(re.sub(r'\s*\(\d+ MR\(s\)\)$', '', str(r))) or {}
        wait = 'trigger auto: AUTO DEPLOY DUE past deploy.autoDueMinutes' if re.sub(r'\s*\(\d+ MR\(s\)\)$', '', str(r)) in auto_t else "waits for a person's deploy <env>"
        res.append({'info': f"deploy {h['text']}" if h.get('state') in ('held', 'waiting', 'until', 'asked') else f"deploy ready: {r} ({wait}{stale})"})
    return res
