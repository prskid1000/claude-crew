"""deploys: the deploy batch of bossy E5 (lib/deploys.py). Verb `deploy` (bossy.py VERBS):
  deploy plan [-Env t] [-Json] [-Offline <fixture>] [-TimeoutSec n] · request -Mrs <refs> -Run <run> [-Note] [-Json] [-Quiet] · record -Env <t,..>
  [-Mrs] [-By] [-Note] · intest [-Apply] [-Quiet] [-Tasks | -Mrs | -Env [-Since]] [-Days 14] (-Env: + MRs that reached the env branches, deploy_compare.py) ·
  compare -Repo -From -To | -Env [-Since] [-Until] [-Json] (deploy_compare.py) · merge · pick -Repo -To -Mrs (one fix onto a deploy branch; deploy_merge.py) · run -To t [-Repo] [-Mrs]
  [-Decision -Agent] · health -Env <t,..> (deploys[].health of each row) · schedule / watch (deploy_schedule.py) · restart -Env <t,..> [-Service] [-WaitMinutes] [-RecheckSeconds] [-Ungated] [-Agent].
intest: deploy_intest.py · request, record, plan: deploy_plan.py · supervise_flags_deploys and deploy words: deploy_supervise.py (re-exported here).
deploy_restart_ssh: the ssh kind's restart (pokey deployed.py imports it). Deploy kinds and paths: pokey.lib.deployed (one registry).
Exit codes: 0 ok · 1 failed / unknown (restart) / REFUSED · 2 usage · 3 restart not run: the host stayed busy.
Sections: L20-322 helpers · L325-382 deploy · L385-543 run · L546-560 health · L563-702 restart · L705-727 moved"""
import base64, concurrent.futures, contextlib, datetime, functools, glob, importlib, json, os, re, subprocess, sys, threading, time
import os.path as osp

from _kit import adapters, cli, config, decisions, host, jsonio, locks, log, paths, proc, stops
from _kit.config import uniq as _uniq
from bossy.lib import util

UTC = datetime.timezone.utc


# ---- helpers: fixtures, MR refs, deploy targets, child probes
_mem = jsonio.member
_ls = functools.partial(config.to_list, drop_blank=True)


def _hhmm_s(t):
    return t.astimezone().strftime('%Y-%m-%dT%H:%M:%S') if t else None


def no_test_rx(lanes=False, intest=False):
    """Get-NoTestRx: targets that are not test envs (deploys[].production, else deploy.productionPattern); lanes: + laneApk;
    intest: an intest_targets() production target stays in (deploy intest probes it)."""
    rx = str(config.setting('deploy.productionPattern', '') or '')
    n, rows = [], [d for r in config.repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target')]
    keep = intest_targets() if intest else set()
    for d in rows:
        t = d['target']
        prod = d.get('production') if d.get('production') is not None else bool(rx and re.search(rx, t, re.I))
        if (prod and t not in keep) or (lanes and d.get('laneApk')):
            n.append(re.escape(t))
    return f"^({'|'.join(n)})$"


def intest_targets():
    """Targets with deploys[].inTest on a row (e.g. a critical env testers check, production or not): an MR live there is enough for inTest."""
    return {d['target'] for r in config.repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target') and d.get('inTest')}


def deploy_targets():
    """[(target, repo, production)] of repos[].deploys (laneApk phones skipped): the names a deploy word is recorded against."""
    prod = no_test_rx()
    return [(d['target'], str(r.get('name') or ''), bool(re.search(prod, d['target'], re.I))) for r in config.repos() for d in _ls(r.get('deploys'))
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
    """Get-CanonMr: <alias>!<iid> -> <repo name>!<iid> (config.repo_row: name, alias or checkout folder)."""
    mm = re.match(r'^(?P<r>[\w.-]+)!(?P<i>\d+)$', str(m or ''))
    rp = config.repo_row(mm['r']) if mm else None
    return f"{rp['name']}!{mm['i']}" if rp and rp.get('name') else m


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
        from pokey.lib.deployed import cached_rows
        _MR_TB = {}
        for k, v in cached_rows(osp.join(paths.kit_path('cache'), 'deployed-rows.json')).items():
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
    m, on = _on_line(c)
    if on:
        memo[c] = on.get('target_branch')   # one that waits is asked again: its line may come
    return None if on is None else (on or m).get('target_branch')   # None: not read


def _on_line(c):
    """(the MR, host.on_line of it) of <repo>!<iid>; ({}, None): not read."""
    rn, _, iid = c.partition('!')
    rp, pj = rn.split('/')[-1], host.host_project(rn.split('/')[-1], raw=True)
    try:
        m = host.invoke('mr.get', {'repo': pj, 'n': iid}) or {}
        return m, (m if m.get('state') != 'merged' else host.on_line(rp, pj, m)) if m.get('target_branch') else None
    except Exception:
        return {}, None


def waits_line(mr):
    """'' when a merged MR is on a main line or deploy branch, else why not: it is on no server yet."""
    c = _c(mr)
    if not host.main_lines(c.split('!')[0].split('/')[-1]):
        return ''
    m, on = _on_line(c)
    tb = m.get('target_branch')
    if on:
        return ''
    lines = ' / '.join(host.main_lines(c.split('!')[0].split('/')[-1]))
    return f'{c}: could not check that {tb or "its target branch"} is on {lines}' if on is None else f'{c} is merged into {tb}, waits for {tb} to reach {lines}'


def mr_changes(c):
    """A merged MR's changes, once per run (deploy targets and product paths share it); a failed call is {} and not kept."""
    if c not in _MR_CH:
        rn, _, iid = c.partition('!')
        try:
            ch = host.invoke('mr.changes', {'repo': host.host_project(rn.split('/')[-1], raw=True), 'n': iid})
        except Exception:
            ch = None
        if not isinstance(ch, dict):
            return {}
        _MR_CH[c] = ch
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
    os.environ['GIT_TERMINAL_PROMPT'] = '0'
    from pokey.lib import deployed

    def one(rp):   # a repo's own hits
        hit = {}
        if util.now() > until:
            return hit
        d_ = str(rp.get('checkout') or '')
        deps = [d for d in _ls(rp.get('deploys')) if d.get('target') in targets and d.get('branch') and d.get('job') and deployed.deploy_kind(d) == 'ci-job']
        want = {}
        for m in mrs:
            mm = re.match(f"^{re.escape(str(rp.get('name')))}!(\\d+)$", _c(m) or '')
            if mm:
                want[mm.group(1)] = m
        if not want or not deps or not d_ or not osp.exists(d_):
            return hit
        p = host.host_project(rp['name'], raw=True)
        sha_of, got, det = {}, {}, {}
        after = (util.now() - datetime.timedelta(days=days + 1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        land = lambda x: next((v for v in (x.get('squash_commit_sha'), x.get('merge_commit_sha'), x.get('sha')) if v), None)
        # a merged MR's landing sha never changes: kept, and the host asked only what merged since the last whole read (12-28: 10 pages a plan)
        keep = osp.join(paths.kit_path('deploys', create=True), f"landed-{rp['name']}.json")
        kept = jsonio.read_json(keep) if osp.exists(keep) else None
        old = (util.now() - datetime.timedelta(days=2 * days + 2)).strftime('%Y-%m-%dT%H:%M:%SZ')
        kept = kept if isinstance(kept, dict) and isinstance(kept.get('shas'), dict) and old < str(kept.get('after')) <= after else {}   # a wider window, or an old file: read it all
        since = (util.now() - datetime.timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ')   # param-ok: the host's clock
        shas, k = dict(kept.get('shas') or {}), host.fails()
        if util.now() < until:
            end = time.time() + (until - util.now()).total_seconds()
            merged = host.merged_since(p, kept.get('at') or after, end)
            shas.update({i: s for i, x in merged.items() if (s := land(x))})
            if host.fails() == k and time.time() < end and len(merged) < 500:   # read whole (5 pages of 100)
                with contextlib.suppress(OSError):   # a cache: the plan goes on
                    jsonio.write_atomic(keep, json.dumps({'after': kept.get('after') or after, 'at': since, 'shas': shas}))
        sha_of = {i: s for i, s in shas.items() if i in want}
        if not sha_of:
            return hit
        host.git_fetch(d_, max(10, int((until - util.now()).total_seconds())), _uniq([d['branch'] for d in deps]))   # never the MRs' targets: one deleted branch in the list and git fetches none of them
        r = proc.git(d_, 'cat-file', '--batch-check', timeout=60, input='\n'.join(_uniq(sha_of.values())) + '\n')
        known = [ln.split(' ')[0] for ln in r.out.splitlines() if re.match(r'^\S+ commit ', ln)]
        if not known:
            return hit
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
                    job = next((j for j in (host.invoke('ci.jobs', {'repo': p, 'id': pl.get('id')}) or []) if host.job_like(j.get('name'), d['job'])), None)
                except Exception:
                    job = None
                if host.ci_state(str((job or {}).get('status') or '')) == 'success':
                    def job_of(q, j=d['job']):
                        got = host.invoke('ci.jobs', {'repo': p, 'id': q.get('id')})
                        if got is None:
                            raise RuntimeError('jobs not read')
                        return host.deploy_job(got, j)
                    try:
                        back = deployed._ci_later(runs, pl, job.get('finished_at'), job_of)
                    except Exception:   # noqa: BLE001 (a run nobody can read may be the rollback: unknown, not live)
                        break
                    base = str((back[0] if back else pl)['sha'])   # an older run's deploy job run again is a rollback: the last finished one is live
                    break
            if not base:
                continue
            r = proc.git(d_, 'rev-list', '--stdin', f'^{base}', timeout=60, input='\n'.join(known) + '\n')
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
    with concurrent.futures.ThreadPoolExecutor(8) as pool:   # param-ok: the repos side by side, each waits on the host
        return {k: v for h in pool.map(one, repos) for k, v in h.items()}


class Child:
    """A kit child (python entry) read line by line; on its deadline the tree is killed and the lines read so far stay."""
    def __init__(self, skill, args, on_line=None):
        self.out, self.err, self.on_line = [], [], on_line
        argv = [proc.python_exe(), '-X', 'utf8', proc.kit_entry(skill), *map(str, args)]
        self.p = proc.spawn_hidden(argv, group=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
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


# ---- deploy: the verb
@cli.aliases(task=['Item', 'Tasks'], timeout_sec=['TimeoutSeconds'])
def deploy(action: str = 'plan', *, env: list = None, mrs: list = None, run='', note='', by='owner', json_=False, offline='', days: int = 14,
           repo: list = None, to='', from_='', commit='', branch='', check='', push=False, mr=False, decision='', wait_minutes: int = None,
           history: int = 300, service='', recheck_seconds: int = None, ungated=False, agent='', prose_ok='', after: list = None,
           strict: list = None, mode='', started: list = None, finished: list = None, apply=False, quiet=False, task: list = None,
           timeout_sec: int = None, since='', until=''):
    """Trigger or poll deployment (`bossy.py deploy`)."""
    acts = ('plan', 'list', 'request', 'record', 'merge', 'pick', 'intest', 'restart', 'run', 'schedule', 'watch', 'compare', 'health')
    if action not in acts:
        cli.stop(f"deploy: unknown action '{action}' ({' | '.join(acts)})")
    envs = _uniq(config.split_list(env or []))
    mrs_l = config.split_list(mrs or [])
    repo_s = ' '.join(repo or [])
    timeout_sec = timeout_sec if timeout_sec is not None else int(util.fparam('deploy.deployedTimeoutSec') or 100)
    if action in ('schedule', 'watch'):
        from bossy.lib import deploy_schedule as ds
        if not envs:
            cli.stop('usage: deploy schedule -Env <target>[,..] [-Mrs <refs> | -Repo <names>] [-After <consumer>=<producer>,..] [-Strict ..] [-Mode auto|parallel|serial] [-Decision <id>] [-Json] · deploy watch -Env <target>[,..] [-Started <name>=<sha>,..] [-Finished <name>=success|failed|skipped,..] [-Note <why skipped>] [-WaitMinutes]')
        if action == 'schedule':
            return ds.schedule(envs, mrs_l, config.split_list(repo or []), config.split_list(after or []), config.split_list(strict or []), mode, decision, json_)
        return ds.watch(envs, config.split_list(started or []), config.split_list(finished or []),
                        wait_minutes if wait_minutes is not None else util.fparam('deploy.pipelineWaitMinutes'), json_, note)
    if action == 'health':
        if not envs:
            cli.stop('usage: deploy health -Env <target>[,<target>..]')
        return deploy_health(envs)
    if action == 'restart':
        if not envs:
            cli.stop('usage: deploy restart -Env <target>[,<target>..] [-Service <a,b>] [-WaitMinutes <deploy.restartWaitMinutes>] [-Ungated] [-Agent <ids>]')
        return deploy_restart(envs, service, wait_minutes, recheck_seconds, ungated, agent)
    if action == 'list':
        from bossy.lib.deploy_merge import deploy_list   # -Env <targets> (none: each target) [-Repo <names>] [-Commit <sha>] [-Mrs <the MRs the person named>]
        return deploy_list(envs or _uniq([t for t, _, _ in deploy_targets()]), config.split_list(repo or []), commit, mrs_l)
    if action == 'merge':
        if not repo_s or not to:
            cli.stop(f"deploy merge: -{'Repo' if not repo_s else 'To'} missing. Usage: bossy.py deploy merge -Repo <checkout> -To <env|deploy branch> [-Branch <its row's branch>] [-From <branch>] [-Commit <sha>] -Mr [-Mrs <refs>] [-Decision <id> -Agent <you>] [-ProseOk '<why>'] (tag deploys: -Push)")
        from bossy.lib.deploy_merge import deploy_merge
        return deploy_merge(repo=repo_s, to=to, branch=branch, from_=from_, commit=commit, check=check, push=push, mr=mr, mrs=mrs or [], decision=decision,
                            wait_minutes=wait_minutes, history=history, agent=agent, prose_ok=prose_ok)
    if action == 'pick':
        if not repo_s or not to:
            cli.stop('usage: deploy pick -Repo <checkout> -To <env> -Mrs <main-line MR refs> [-Branch <row branch>] [-From <branch>] [-Decision <id> -Agent <you>]')
        from bossy.lib.deploy_merge import deploy_pick
        return deploy_pick(repo=repo_s, to=to, mrs=mrs_l, branch=branch, from_=from_, decision=decision, agent=agent,
                           wait_minutes=wait_minutes)
    if action == 'run':
        if not to:
            cli.stop('usage: deploy run -To <target> [-Repo <name>] [-Mrs <refs>] [-Decision <id> -Agent <you>]')
        return deploy_run(to, repo_s, mrs_l, decision, agent)
    if action == 'compare':
        from bossy.lib import deploy_compare
        return deploy_compare.compare(config.split_list(repo or []), from_, to, envs, since, until, days, json_)
    if action == 'intest':
        from bossy.lib.deploy_intest import mark_in_test
        return mark_in_test(apply=apply, quiet=quiet, task=task or [], days=days, from_mrs=mrs_l, env=envs, timeout_sec=timeout_sec, since=since)
    from bossy.lib.deploy_plan import plan
    return plan(action, envs, mrs_l, run, note, by, json_, offline, days, quiet, timeout_sec, decision)


# ---- run: each deploys[] row of a target through its kind's deploy verb, on a person's word
def run_files(to, repo=''):
    """The intent files of a target's deploy runs (repo: that row's one, there or not)."""
    dd = paths.kit_path('deploys', create=True)
    return [osp.join(dd, f'running-{paths.slug(to)}@{paths.slug(repo)}.json')] if repo else glob.glob(osp.join(glob.escape(dd), f'running-{glob.escape(paths.slug(to))}@*.json'))


def by_merge(d):
    """Its deploy verb is deploy merge, which marks the word's row itself (the MR, the tag), or a person's."""
    from pokey.lib import deployed
    return deployed.repeatable(d) and deployed.deploy_kind(d) != 'laneApk'


def run_alive(j):
    return isinstance(j, dict) and bool(j.get('pid')) and bool(proc.pid_alive(int(j['pid']), j.get('start')))


def _read_run(rf):
    """The intent, {} when there is none; a file that does not parse (NUL-filled by a power cut) = {word: ''}: unknown, never none."""
    if not osp.exists(rf):
        return {}
    j = jsonio.read_json(rf)
    return j if isinstance(j, dict) and j.get('word') else {'word': ''}


def _claim_run(rf, d, me, decision=''):
    """'' once this row's intent is on disk, else why it may not start: a deploy in flight, or a run cut on the same word (an unreadable
    intent: any word; the standing auto word: any cut run). A row that is safe to repeat (deployed.repeatable) only waits for a live run."""
    from pokey.lib import deployed

    def ask(verb):   # None: no such verb or no answer = unknown
        try:
            return deployed.run_deploy_kind(d, verb, {'repo': host.host_project(me['repo'], raw=True), 'name': me['repo']})
        except Exception:
            return None
    was, why, ship = _read_run(rf), '', {}
    live = run_alive(was)
    listed = next((r.get('list') for r in decisions.records() if str(r.get('id')) == me['word']), None)   # a yes given to no list goes on as the auto word does, no further
    if not live and not deployed.repeatable(d):
        if ask('isRunning'):
            why = "its deploy kind says one is in flight on this target (maybe another repo's): wait for it; this repo's: deploy record it, else run this again"
        elif was and (me['word'] == 'config' or was.get('word') in ('', me['word']) or not listed):   # never restarted by itself or by the standing auto word: the cut run's child (ssh, a script) may still run
            ld = ask('lastDeploy')
            last = util.parse_at(ld.get('at')) if isinstance(ld, dict) else None
            why = (f"the run of {_hhmm_s(util.parse_at(was.get('at'))) or f'an unreadable intent file {rf}'} (agent {was.get('agent') or '?'}, commit {str(was.get('commit') or '?')[:10]}) was cut or ended without a result; "
                   f"the target's last deploy: {_hhmm_s(last) if last else 'it cannot say'}. Check it there; it went out: deploy record -Env {me['target']} -Mrs <refs>; "
                   f"it did not: {'a new word from a person, given to its deploy list' if was.get('word') not in ('', 'config') else f'delete {rf}'}")   # config: an auto target has no other word
    if not why and not by_merge(d):   # a no, a withdraw or another use while the target was asked
        from bossy.lib.deploy_merge import carries_left_out, deploy_word, pin_refusal, unlisted
        word, rp = '' if me['word'] == 'config' else me['word'], config.repo_row(me['repo']) or {'name': me['repo']}
        if stops.stops() and rp.get('checkout') and util.git('fetch', '-q', 'origin', cwd=rp['checkout']).code:   # the tip compared below is the remote's, not the last fetched one
            why = NO_FETCH
        why = why or deploy_word(me['target'], decision, me['agent'] if decision else '', repo=me['repo'], started=True)[1] or pin_refusal(word, me['mrs'], envs=[me['target']])[1] or \
            carries_left_out(word, me['target'], rp, str(rp.get('checkout') or ''), lambda: str(deployed._head(rp, d) or ''), fetch=str(d.get('branch') or '')) or \
            unlisted(decision, me['target'], rp, d, str(rp.get('checkout') or ''), lambda: ship.setdefault('sha', str(deployed._head(rp, d) or '')), mrs=me['mrs'])   # -Mrs names what it is for, the code says what ships
        if (tip := ship.get('sha') or str(deployed._head(rp, d) or '')) and tip != me['commit'] and not why:   # that check fetched
            why = 'the deploy branch moved after the stop check, and a stop is open: run the same command again' if stops.stops() else ''
            me['commit'] = tip
    with locks.locked(rf):
        now = _read_run(rf)
        if run_alive(now):
            return f"already running since {_hhmm_s(util.parse_at(now.get('at')))} (word {now.get('word')}, agent {now.get('agent') or '?'}, MRs {', '.join(now.get('mrs') or []) or 'none named'}, pid {now['pid']})"
        if not why and (live or now != was) and not deployed.repeatable(d):   # its checks above did not see this state
            return 'its intent changed while this start was checked: run the same command again'
        if not why and not by_merge(d):   # taken before the start: a cut or timed-out run spends the word, deploy record never gives it back
            from crafty.lib import process_gates
            why = process_gates.deploy_row(decision, me['repo'], me['target'], str(d.get('branch') or ''), [f"run {me['at']}"], claim=True, by=me['agent'])
        if not why:
            jsonio.write_atomic(rf, json.dumps(me))
    return why


NO_FETCH = 'a stop is open and git fetch origin failed: what would ship is unknown; run it again'


def _stopped_in(r, d):
    """'' or why this row waits: its head holds a merged MR of stopped work that the target's last deploy did not."""
    if not stops.stops():
        return ''
    from bossy.lib.deploy_merge import stopped_inside
    from pokey.lib import deployed
    if r.get('checkout'):   # a deploy ships the remote's head, not the last fetched one
        if util.git('fetch', '-q', 'origin', cwd=r['checkout']).code:
            return NO_FETCH
    try:
        ld = deployed.run_deploy_kind(d, 'lastDeploy', {'repo': host.host_project(str(r.get('name')), raw=True), 'name': str(r.get('name'))})
    except Exception:
        ld = None
    ran = str(ld.get('commit') or '') if isinstance(ld, dict) else ''   # what the target says it runs; '' or a commit this checkout lacks: nothing is known to be live (dates prove nothing)
    head = str(deployed._head(r, d) or '')
    why = stopped_inside(r.get('checkout') or '.', str(r.get('name')), head, ran if head else '')
    return why if ran or not why else f"{why}; {d.get('target') or 'the target'} does not say which commit it runs, so nothing counts as live"


def deploy_run(to, repo, mrs, decision, agent):
    """Execute one scheduled deploy run entry."""
    rows = [(r, d) for r in config.repos() if not repo or r.get('name') == repo for d in _ls(r.get('deploys')) if str(d.get('target')) == to]
    if not rows:
        cli.stop(f"deploy run: no repos[].deploys[] row with target {to}{f' in {repo}' if repo else ''}")
    from bossy.lib.deploy_merge import deploy_word, pin_refusal
    word, why = deploy_word(to, decision, agent if decision else '', repo=repo)   # checked here and per row, used as a target's deploy starts
    wid = decision or (word.split()[1] if word else '')
    pin, off = pin_refusal('' if wid == 'config' else wid, mrs, envs=[to]) if not why else ({}, '')   # no -Decision: the word the check picked limits it
    why = why or off or (f"word {wid} is pinned at {pin['commit']}; use deploy merge -Commit" if pin.get('commit') else '')
    if why:
        print(f'REFUSED deploy run -To {to}: {why}; nothing started')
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
        if len(rows) > 1 and (why := deploy_word(to, decision, agent if decision else '', repo=str(r.get('name')), started=True)[1]):   # a no given while an earlier row ran
            failed += 1
            print(f"REFUSED deploy run {r.get('name')} -> {to}: {why}; nothing started")
            continue
        rf, t0 = run_files(to, str(r.get('name')))[0], paths.kit_stamp()
        me = {'word': word.split()[1], 'target': to, 'repo': str(r.get('name')), 'commit': str(deployed._head(r, d) or ''), 'mrs': mrs, 'agent': agent,
              'at': t0, 'kind': kd, 'pid': os.getpid(), 'start': proc.pid_start(os.getpid())}
        why = _stopped_in(r, d) or _claim_run(rf, d, me, decision)
        if why:
            failed += 1
            print(f"REFUSED deploy run {r.get('name')} -> {to}: {why}; nothing started")
            continue
        try:
            if not has:
                o = deployed.cmd_deploy({'d': d, 'repo': r, 'mrs': mrs, 'sha': me['commit']})
            else:
                o = deployed.run_deploy_kind(d, 'deploy', {'repo': r, 'env': to, 'mrs': mrs, 'decision': decision, 'sha': me['commit']}) or {}   # sha: the checked commit ships, wherever the branch is by now
        except Exception as e:
            o = {'note': str(e)}
        o = o if isinstance(o, dict) else {'id': str(o)}
        ref = next((x for x in (o.get('url'), o.get('id')) if x), '')
        note = f" · {o['note']}" if o.get('note') else ''
        failed += not o.get('id')
        print(f"{'DEPLOY' if o.get('id') else 'FAILED'} {r.get('name')} -> {to} ({kd}){f': {ref}' if o.get('id') else ''}{note}")
        if decision and o.get('id') and o.get('id') != 'manual':   # manual: only waits for a person; auto spends no person's word
            deploy_word(to, decision, agent, use=True, repo=str(r.get('name')))
        if not by_merge(d) and not o.get('id') and (o.get('notStarted') or deployed.repeatable(d)):
            from crafty.lib import process_gates
            process_gates.deploy_row_free(decision, str(r.get('name')), to, str(d.get('branch') or ''))
        elif not by_merge(d) and decision:   # its claim used the word: the log line supervise reads
            log.write_log('decisions-log', 'used', {'id': decision, 'gate': 'deploy', 'usedBy': agent or 'unknown'})
        if o.get('merged'):   # its branch pipeline deploys: watch confirms the commit live
            print(f"Next: bossy.py deploy watch -Env {to} -Started {r.get('name')}=<merge sha>")
        elif o.get('id') != 'manual':   # no CI run to poll: the schedule item takes this run's own clock
            from bossy.lib.deploy_schedule import mark_run
            try:
                mark_run(to, str(r.get('name')), t0, bool(o.get('id')))
            except (OSError, ValueError, TimeoutError) as e:
                print(f'deploy run: schedule not updated ({e}): deploy watch -Finished {r.get("name")}=success|failed')
        if o.get('id') or o.get('notStarted') or deployed.repeatable(d):   # last, and only on a known outcome: after a cut or a timeout it may still run, the next start reads the intent
            with contextlib.suppress(OSError):
                os.remove(rf)
    return 1 if failed else 0


# ---- health: each deploys[] row's health URL, one read-only GET
def deploy_health(targets):
    """Print one HEALTH line per deploys[] row of each target; exit 1 on a failed, missing or unknown one."""
    from pokey.lib import deployed
    bad, gap = 0, 'a config gap, no failed deploy: an ASK line and a check by hand, never a rollback or a pass'
    for t in targets:
        rows = [(r, d) for r in config.repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target') == t]
        if not rows:
            print(f'HEALTH UNKNOWN {t}: no repos[].deploys[] row with this target; {gap}')
        bad += not rows
        for r, d in rows:
            st, line = ('na', 'a phone lane: no server to ask') if deployed.deploy_kind(d) == 'laneApk' else deployed.health(d)
            print(f"HEALTH {st.upper()} {t} {r.get('name')}: {line}{f'; {gap}' if st == 'missing' else ''}")
            bad += st not in ('ok', 'na')
    return 1 if bad else 0


# ---- restart: an ssh deploy's services, gated by its busy check right before each restart
def deploy_restart(targets, service='', wait_minutes=None, recheck_seconds=None, ungated=False, agent=''):
    """Restart deployed target service via command.restart, deploy-kind restart, or ssh config (raising if unconfigured)."""
    from pokey.lib import deployed
    for t in targets:
        d = next((d for r in config.repos() for d in _ls(r.get('deploys')) if d.get('target') == t), None)
        kd = deployed.deploy_kind(d) if d else None
        cmd_r = (d or {}).get('command', {}) or {}
        if d and kd != 'ssh' and (kd == 'command' or not cmd_r.get('restart')) and adapters.has_cap('deploy-kind', kd, 'restart'):
            err, host.LAST_FAILED = '', None
            try:
                o = deployed.run_deploy_kind(d, 'restart', {'service': service, 'agent': agent})
                if host.LAST_FAILED:   # awsStack, laneApk: a failure is a text plus this flag
                    o, err = None, str(o)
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
                o = deployed.cmd_restart({'d': d, 'service': service})
            except Exception as e:
                print(f'FAILED deploy restart {t}: {e}')
                return 1
            log.write_log('deploy-log', 'restart', {'target': t, 'services': config.split_list([service]), 'gated': False, 'kind': f'{kd} command.restart'})
            print(f'RESTARTED {t} (deploy kind {kd}, command.restart): {o}')
            continue
        if not ((d or {}).get('ssh') or {}).get('host'):
            print(f"deploy restart: {t} has no repos[].deploys[].ssh (host, key, service) and its kind ({kd or 'none'}) has no restart: restart it by the org's deploy rules")
            return 2
        print(deploy_restart_ssh(t, d, service, wait_minutes, recheck_seconds, ungated))


def busy_check(busy):
    """The host's shell lines (bash) of one busy check: output = BUSY=1 and LIVE= rows; none = idle only when each part of the pipeline ran (the first of several: 0; the
    others 0, or 1 as a search that finds nothing, with no error text), else CHECKFAIL=<exit codes>. Both end the script before a restart. The check must be one pipeline
    (after a ';' or '||' only the last part is judged). Its text goes by the environment: on a command line, pgrep -f would find the check itself."""
    from pokey.lib import deployed
    return ("X=$(mktemp) || { echo CHECKFAIL=mktemp; exit 0; }\n"
            f"O=$(LC_ALL=C KITB={deployed.sq(busy + chr(10) + 'S=${PIPESTATUS[*]}; echo; echo KITRC=$S')} bash -c 'eval \"$KITB\"' </dev/null 2>\"$X\"); E=$?; W=$(head -c 200 \"$X\"); rm -f \"$X\"\n"
            "RC=$(printf '%s\\n' \"$O\" | sed -n 's/^KITRC=//p' | tail -n 1); B=$(printf '%s\\n' \"$O\" | sed '/^KITRC=/d;/^[[:space:]]*$/d')\n"
            "if [ -n \"$B\" ]; then echo BUSY=1; printf '%s\\n' \"$B\" | head -n 5 | sed 's/^/LIVE=/'; exit 0; fi\n"
            "set -- ${RC:-$E}; F=; [ $# -gt 1 ] && [ \"$1\" != 0 ] && F=1; for c in \"$@\"; do [ \"$c\" -gt 1 ] && F=1; [ \"$c\" = 1 ] && [ -n \"$W\" ] && F=1; done\n"
            "if [ -n \"$F\" ]; then echo \"CHECKFAIL=$*\"; exit 0; fi")


def _host_args(s, lines, sec):
    """The ssh arguments that run these shell lines (bash) on deploys[].ssh's host."""
    from pokey.lib import deployed
    b64, key = base64.b64encode('\n'.join(lines).encode('utf-8')).decode(), deployed.ssh_key(s)
    return (['-i', key] if key else []) + ['-o', 'BatchMode=yes', '-o', f'ConnectTimeout={min(15, sec)}', '-o', 'StrictHostKeyChecking=accept-new', s.get('host'), f'echo {b64} | base64 -d | bash']


def host_busy(d):
    """One bounded look with the target's own busy check: (busy | idle | unknown, what it saw); ('', '') = the target has none."""
    from pokey.lib import deployed
    s = d.get('ssh') or {}
    if not s.get('host') or not s.get('busy'):
        return '', ''
    sec = int(util.fparam('deploy.sshTimeoutSec') or 30)
    got = deployed.bounded_ssh(_host_args(s, [busy_check(s['busy']), 'echo IDLE=1'], sec), sec + 15)
    got = got if isinstance(got, list) else str(got or '').splitlines()
    if 'BUSY=1' in got:
        return 'busy', ' | '.join(x[5:] for x in got if x.startswith('LIVE='))
    bad = next((x[10:] for x in got if x.startswith('CHECKFAIL=')), '')
    return ('idle', '') if 'IDLE=1' in got else ('unknown', f'the busy check failed on {s["host"]} (exit {bad} of its parts)' if bad else f'the busy check got no answer from {s["host"]}')


def deploy_restart_ssh(t, d, service='', wait_minutes=None, recheck_seconds=None, ungated=False):
    """Restart target service over SSH returning serialized output lines (exit 1 refused / failed, 2 usage, 3 host busy)."""
    wait_minutes = util.fparam('deploy.restartWaitMinutes') if wait_minutes is None else wait_minutes
    recheck_seconds = int(util.fparam('deploy.restartRecheckSec')) if recheck_seconds is None else recheck_seconds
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
        end(f"REFUSED deploy restart {t}: no deploys[].ssh.busy (one shell pipeline that prints live work on the host, e.g. running agent turns): set it, or -Ungated when nothing on {s.get('host')} can be cut; nothing restarted", 1)
    end_at = time.time() + wait_minutes * 60
    done, busy_said = [], None
    sec = int(util.fparam('deploy.sshTimeoutSec') or 30)
    sq = deployed.sq
    for _try in range(int(wait_minutes * 60 / max(1, recheck_seconds)) + 2):   # the REFUSED check below ends it first
        left = [v for v in svcs if v not in done]
        su = "'sudo -n'" if deployed.ssh_sudo(s) else ''
        sh = [f'SU={su}']
        for v in left:
            if s.get('busy'):
                sh.append(busy_check(s['busy']))
            st = cmd(s, 'status', v)
            sh.append(f"$SU {cmd(s, 'restart', v)}; R=$?; echo \"DONE={v} $R\"; echo \"ACTIVE={v} {f'$({st} 2>/dev/null)' if st else ''}\"; [ $R -eq 0 ] || exit 0")
        sh.append('echo END=1')
        args = _host_args(s, sh, sec)
        try:
            with stops.acting(f'restart {t}'):   # each try: a stop may come while the host is busy
                got = deployed.bounded_ssh(args, sec + 120)
        except stops.Stopped as e:
            end(f"REFUSED deploy restart {t}: {e}{f' (restarted before: {chr(44).join(done)})' if done else ''}", 1)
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
        if bad := next((l[10:] for l in got if l.startswith('CHECKFAIL=')), ''):
            end(f"REFUSED deploy restart {t}: the busy check itself failed on {s.get('host')} (exit {bad} of its parts), so running work is unknown{f'; restarted before: {chr(44).join(done)}' if done else ''}: "
                "correct deploys[].ssh.busy or its rights there, then restart again", 1)
        if 'BUSY=1' not in got:
            end(f"UNKNOWN deploy restart {t}: no answer from {s.get('host')} (ssh failed or timed out){f'; restarted: {chr(44).join(done)}' if done else ''}; restart state unknown: check the services on the host before a retry", 1)
        live = ' | '.join(l[5:] for l in got if l.startswith('LIVE='))
        if time.time() + recheck_seconds > end_at:
            nd = ', '.join(v for v in svcs if v not in done)
            end(f"NOT RUN deploy restart {t}: live work on {s.get('host')} after {wait_minutes:g} min ({live}); {f'restarted: {chr(44).join(done)}, not: ' if done else 'not restarted: '}{nd} (bossy.py decide ask)", 3)
        if live != busy_said:
            msg = f"BUSY {t}: live work on {s.get('host')} ({live}): re-check every {recheck_seconds} s (until {time.strftime('%H:%M', time.localtime(end_at))})"
            lines.append(msg)
            print(msg, file=sys.stderr)
        busy_said = live
        time.sleep(recheck_seconds)
    end(f"NOT RUN deploy restart {t}: live work on {s.get('host')} after {wait_minutes:g} min; not restarted: {', '.join(v for v in svcs if v not in done)} (bossy.py decide ask)", 3)


# ---- moved: inTest in deploy_intest.py, the plan in deploy_plan.py, supervise and deploy words in deploy_supervise.py;
# loaded on first use (no import cycle)
_MOVED = {
    'bossy.lib.deploy_intest': (
        'intest_probe_sec', 'intest_summary', 'keep_why', 'mark_in_test', 'track_blocker'
    ),
    'bossy.lib.deploy_plan': (
        '_json_part', '_pend_edit', '_probe_plan', '_record_env_change', 'deploy_running', 'plan', 'plan_data',
        'plan_riding', 'riding_mrs'
    ),
    'bossy.lib.deploy_supervise': (
        '_HEADS', '_sid', 'auto_due', 'auto_word', 'deploy_condition', 'deploy_condition_met', 'deploy_heads', 'deploy_holds', 'deploy_rows_settled',
        'deploy_run_records', 'deploy_word_kind', 'proceed_word', 'supervise_flags_deploys'
    ),
}


def __getattr__(name):
    """old `deploys.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
