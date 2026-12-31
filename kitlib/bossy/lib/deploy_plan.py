"""deploy_plan: bossy.py deploy plan / request / record (lib/deploy_plan.py): which merged MRs ride to which env, the pending requests, recorded deploys.
Usage: deploy plan [-Env t] [-Json] [-Offline <fixture>] [-TimeoutSec n] · request -Mrs <refs> -Run <run> [-Note] [-Json] [-Quiet] · record -Env <t,..> [-Mrs] [-By] [-Note]
 (the deploy verb in deploys.py calls plan(); deploys.py re-exports these names).
Exit codes: 0 ok · 1 failed / REFUSED · 2 usage.

Sections: L18-537 plan"""
import concurrent.futures, contextlib, datetime, json, os, re, sys, threading, time
import os.path as osp

from _kit import cli, config, host, jsonio, locks, log, markdown, params, paths, proc
from _kit.config import uniq as _uniq
from bossy.lib import util
from bossy.lib.deploys import (Child, _c, _hhmm_s, _ls, _mem, _nt, _repo_of, _rows, canon_mr, deployed_by_ancestry, mr_deploy_targets, mr_target_branch,
                               mr_tb_memo, no_test_rx, run_alive, run_files)
from bossy.lib.deploy_supervise import deploy_word_kind, rec_answer


# ---- plan: request, record, plan
def _record_env_change(odd, envs, decision, by, note):
    """deploy record of an env outside repos[].deploys: only with an answered deploy word naming that env and a -Note of the change."""
    df = osp.join(paths.kit_path('decisions'), f'{util.id_alias(decision, paths.kit_path("decisions"))}.json')
    with locks.locked(df):
        w = jsonio.read_json(df) or {}
        named = {x.strip().lower() for x in str(w.get('item') or '').split(',')}
        bad = [e for e in odd if e.lower() not in named]
        kind, spent = deploy_word_kind(rec_answer(w), w.get('question'), item=w.get('item')), w.get('usedBy') == 'deploy record'   # one word, one option change
        if w.get('status') != 'answered' or w.get('gate') != 'deploy' or bad or kind != 'yes' or spent or len(odd) != len(envs) or not note:
            why = ('-Note <the option change> missing' if not note else f"{decision} is no answered deploy word naming {', '.join(bad or odd)}"
                   if w.get('status') != 'answered' or w.get('gate') != 'deploy' or bad else f'{decision} answered {kind}: no go'
                   if kind != 'yes' else f"{decision} already recorded a change at {w.get('usedAt')}: a new change needs a new word"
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
        if change(p) is False:   # nothing new: no write
            return
        jsonio.write_atomic(pf, json.dumps(p, indent=2, ensure_ascii=False))


def deploy_running(to):
    """Return True if a deploy pipeline/marker for target is actively running."""
    return any(run_alive(jsonio.read_json(f)) for f in run_files(to))


def riding_mrs(repo, checkout, branch, pin, tracked, github=False, dep=None):
    """[{mr, tracked, subject}] of every MR a deploy of <branch> up to <pin> carries (first-parent log origin/<branch>..<pin>), tracked or not
    (opsy 2026-12-09: untracked MRs riding in a pinned merge were found only by git log); dep with paths: only commits touching them; None: the log failed."""
    from pokey.lib import deployed
    pf = bool(dep and deployed.deploy_paths(dep))
    fl = ['-m', '--name-only', '--format=%x1e%s%n%b%x1f'] if pf else ['--format=%x1e%s%n%b']   # -m --first-parent: a merge's files vs its main line
    r = util.git('log', '--first-parent', *fl, f'origin/{branch}..{pin}', cwd=checkout, timeout=60)   # param-ok: hang bound
    if r.code:
        return None
    out = []
    for c in (r.out or '').split('\x1e'):
        c, _, files = c.partition('\x1f')
        c = c.strip()
        if pf and not deployed.deploy_touched(dep, [f.strip() for f in files.splitlines() if f.strip()]):
            continue   # outside the deploy's paths: its job builds none of it
        subject, _, body = c.partition('\n')
        n = host.mr_of_commit(subject, body, 'github' if github else None)   # the host's own merge text (KA8-53d G1-06)
        ref = f'{repo}!{n}' if n else ''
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
                got = riding_mrs(str(r['name']), r['checkout'], d['branch'], pin_c, tracked, gh, d) if pin_c else None
                if got is None and src:   # the pin is another repo's commit: this repo up to its source branch
                    got = riding_mrs(str(r['name']), r['checkout'], d['branch'], f'origin/{src}', tracked, gh, d)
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
            cli.stop('usage: deploy request -Mrs <repo>!<iid>,... -Run <run> [-Note ..]')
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
        new = []

        def once(p):   # a run asked again (a resumed one): only its MRs not pending yet
            have = [_c(m) for q in _ls(p.get('requests')) if q.get('run') == run for m in _ls(q.get('mrs')) if _c(m) not in (q.get('recorded') or {})]   # on one server already: asked again
            new.extend(m for m in mrs if _c(m) not in have)
            if not new:
                return False
            p['requests'] = _ls(p.get('requests')) + [{'at': paths.kit_stamp(), 'run': run, 'mrs': new, 'note': note}]
        _pend_edit(pf, once)
        if not json_:
            print(f"requested a deploy for {', '.join(new)} ({run})" if new else f"already requested: {', '.join(mrs)} ({run}); nothing written")
        if quiet:
            if json_:
                trigs = {config.deploy_trigger(d.get('target')) for m in mrs for r in config.repos() if r.get('name') == _repo_of(m) for d in _ls(r.get('deploys'))}
                trig = 'ask' if 'ask' in trigs else trigs.pop() if len(trigs) == 1 else str(config.setting('deploy.trigger', 'owner') or 'owner').lower()
                print(json.dumps([{'trigger': trig, 'mrs': mrs}], separators=(',', ':')))
            return
    if action == 'record':
        known = _uniq([d.get('target') for r in config.repos() for d in _ls(r.get('deploys')) if d.get('target')])
        odd = [e for e in envs if e not in known]
        if not envs:
            cli.stop("usage: deploy record -Env <target>[,<target>..] [-Mrs ..] [-By ..] [-Note ..] · an env-option change: -Env <env> -Decision <its deploy word> -Note '<option=value>'")
        if odd and decision:   # an env-option change (no repos[].deploys row): recorded against its own deploy word, which it spends (2026-12-08: dec-set-website-6)
            return _record_env_change(odd, envs, decision, by, note)
        if odd:
            print(f"deploy record: unknown target(s) {', '.join(odd)}: use the repos[].deploys names ({', '.join(known) if known else 'none configured'}); nothing recorded")
            return 2
        t_of = {str(r.get('name')): [d.get('target') for d in _ls(r.get('deploys'))] for r in config.repos()}
        pend_mrs = [] if mrs or not osp.exists(pf) else [(m, (q.get('recorded') or {}).get(_c(m), [])) for q in _ls((jsonio.read_json(pf) or {}).get('requests')) for m in _ls(q.get('mrs'))]
        for e in envs:   # no -Mrs: the env's batch = the pending requests this record clears, so intest -Env checks those tasks (opsy 2026-12-10); a guess, never proof of a deploy (mrs)
            em = mrs or _uniq([m for m, was in pend_mrs if e not in was and e in t_of.get(_repo_of(m), [])])
            log.write_log('deploy-log', 'record', {'target': e, 'mrs': mrs, 'batch': [] if mrs else em, 'by': by, 'note': note})
            for f in [f for n in {_repo_of(_c(m)) for m in mrs} if n for f in run_files(e, n)] if mrs else run_files(e):   # a cut deploy run of a recorded row is settled
                with locks.locked(f):
                    j = jsonio.read_json(f)
                    own = {_c(m) for m in _ls(j.get('mrs'))} if isinstance(j, dict) else set()
                    if not run_alive(j) and (not mrs or own <= {_c(m) for m in mrs}):
                        with contextlib.suppress(OSError):
                            os.remove(f)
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
        need = {str(r.get('name')): {d.get('target') for d in _ls(r.get('deploys')) if d.get('target') and not d.get('laneApk') and not _nt(d['target'])} for r in config.repos()}
        if osp.exists(pf):
            feeds = {m: set(got) if (got := mr_deploy_targets(m, config.repos())) or mr_deploy_targets(m, config.repos(), no_paths=True) else None for q in _ls((jsonio.read_json(pf) or {}).get('requests')) for m in _ls(q.get('mrs'))}   # before the lock: it may ask the host

            def ch(p):   # a request ends when every server its MR feeds is recorded
                for q in _ls(p.get('requests')):
                    rec, left = q.get('recorded') or {}, []
                    for m in _ls(q.get('mrs')):
                        srv, k = need.get(_repo_of(m), set()), _c(m)
                        srv = srv if feeds.get(m) is None else srv & feeds[m]   # None: a feature branch, it may reach every one later; empty: its files feed none
                        if k in done or not done and (srv or need.get(_repo_of(m), set())) & set(envs):   # it feeds none: any server of its repo
                            rec[k] = sorted({*rec.get(k, []), *envs})
                        if k not in rec or srv - set(rec[k]):
                            left.append(m)
                    q['mrs'] = left
                    if rec := {k: v for k, v in rec.items() if k in map(_c, left)}:
                        q['recorded'] = rec
                p['requests'] = [q for q in _ls(p.get('requests')) if _ls(q.get('mrs'))]
            _pend_edit(pf, ch)
        print(f"recorded the deploy of {', '.join(envs)}{f' ({chr(44).join(mrs)})' if mrs else ''}. Next: once pokey.py deployed shows them live, bossy.py deploy intest -Apply")
        return
    repos = config.repos()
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
    recorded = {}
    for q in pend:
        for m in _ls(q.get('mrs')):
            cand[m] = f"requested by {q.get('run')}"
            got = set((q.get('recorded') or {}).get(_c(m), []))
            recorded[m] = recorded[m] & got if m in recorded else got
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
    logged = list(log.read_log(['deploy-log'], log.ALL))   # read twice: MANUAL rows, then each target's last deploy
    host_err = None
    rec_of = {f"{_c(m)}|{x.get('target')}": 1 for x in logged for m in _ls(x.get('mrs'))}
    feeds = {}

    def feeds_of(m):
        if m not in feeds:
            feeds[m] = mr_deploy_targets(m, repos, fx, None, no_paths=not fx)
        return feeds[m]
    out_plan, off_line = [], {}

    def off_of(m, t):
        """(target branch, source branches) when the MR merged into neither a source branch of <t> nor its deploy branch, else None."""
        rp = next((x for x in repos if x.get('name') == _repo_of(m)), {})
        ds = [d for d in _ls(rp.get('deploys')) if d.get('target') == t]
        tb = mr_target_branch(m, fx)
        srcs = _uniq([b for d in ds for b in _ls(d.get('from'))]) or list(host.main_lines(str(rp.get('name') or '')) or []) or _ls(rp.get('target'))
        return (tb, srcs) if tb and srcs and tb not in srcs and tb not in [d.get('branch') for d in ds] else None
    from pokey.lib import deployed
    asked = {}

    def read_row(d, ka):
        """[isRunning, lastDeploy, error, isRunning unread] of one deploy row: in order, so lastDeploy finds isRunning's CI reads in the memo."""
        got, k = [], deployed.deploy_kind(d)
        tells = k in ('ci-job', 'branch-mr', 'ssh', 'awsStack') or k == 'command' and bool((d.get('command') or {}).get('isRunning'))   # a kind that can tell
        try:
            for v in ('isRunning', 'lastDeploy'):
                got.append(deployed.run_deploy_kind(d, v, ka))
        except Exception as e:
            return [*got, None, None][:2] + [str(e) or type(e).__name__, not got or got[0] is None and tells]
        dark = got[0] is None and tells   # a read that failed is None, never an exception; a kind that cannot tell is None too
        return [*got, 'no answer' if dark else None, dark]
    if not fx:   # what the loop below reads from the host, ssh and the cloud, side by side: one by one it was 50 s of a 148 s plan
        mr_tb_memo()
        with concurrent.futures.ThreadPoolExecutor(8) as pool:   # param-ok: network waits
            for m in [m for m in cand if any(r and r.get('state') in ('NOT-DEPLOYED', 'MANUAL', 'UNKNOWN') for r in rows_of(m))]:
                pool.submit(mr_target_branch, m)
            for r, d in [(r, d) for r in repos for d in _ls(r.get('deploys')) if d.get('target') in targets and (deployed.deploy_kind(d) != 'ci-job' or (d.get('branch') and d.get('job')))]:
                ka = {'repo': host.host_project(r['name'], raw=True), 'name': str(r['name'])}
                asked.setdefault(d['target'], []).append((ka['name'], pool.submit(read_row, d, ka)))
    for t in targets:
        batch = []
        for m in list(cand):
            for r in [r for r in rows_of(m) if r.get('target') == t and (r.get('state') == 'NOT-DEPLOYED' or (r.get('state') == 'MANUAL' and not rec_of.get(f'{canon_mr(m)}|{t}')))]:
                if t not in feeds_of(m) or m not in task_of and t in recorded.get(m, ()):   # untracked and recorded there: only the repo's other servers wait
                    continue
                if off := off_of(m, t):   # a feature-branch MR: no deploy carries it until that branch merges
                    off_line.setdefault(m, off)
                    continue
                ma = r.get('mergedAt')
                batch.append({'mr': m, 'task': task_of.get(m), 'state': r.get('state'), 'detail': r.get('detail'), 'why': cand[m], 'mrState': str(r.get('mrState') or ''), 'mergedAt': str(ma or '')})
        last, src, last_by, env_at = None, '', {}, None
        ran = lambda l: l.get('event') == 'record' or l.get('event') == 'timing' and l.get('status') == 'success'   # a failed, skipped or restart row put nothing new there
        for l in [l for l in logged if l.get('target') == t and ran(l)]:
            la = util.parse_at(l.get('at'))
            if not la:
                continue
            if not last or la > last:
                last, src = la, f"kit log ({l.get('by')})"
            of = [l['repo']] if l.get('repo') else _uniq([_repo_of(m) for m in _ls(l.get('mrs'))])
            if not of and (not env_at or la > env_at):
                env_at = la
            for lr in of:
                if not last_by.get(lr) or la > last_by[lr]:
                    last_by[lr] = la
        running, unread = deploy_running(t), ''
        if fx:
            ci = util.parse_at(_mem(fx.get('lastCi'), t))
            if ci:
                env_at = ci if not env_at or ci > env_at else env_at
                if not last or ci > last:
                    last, src = ci, 'CI'
        else:
            for rn, got in asked.get(t, []):
                going, ld, err, dark = got.result()
                running, host_err = running or bool(going), host_err or err
                if dark:
                    unread = unread or f'cannot read whether a deploy of {rn} runs: {err}'
                la = util.parse_at(ld.get('at')) if isinstance(ld, dict) else None
                if la and (not last or la > last):
                    last, src = la, str(ld.get('source') or '')
                if la and (not last_by.get(rn) or la > last_by[rn]):
                    last_by[rn] = la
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
        if unread and batch and not running:
            why = unread
        trigger = config.deploy_trigger(t)
        status = ('UNKNOWN' if why and not batch else 'NOTHING' if not batch else 'DEPLOYING' if running else 'UNKNOWN' if unread else 'READY' if trigger != 'ask'
                  else 'WAIT' if nxt and util.now() < nxt else 'ASK')
        out_plan.append({'target': t, 'status': status, 'trigger': trigger, 'last': _hhmm_s(last), 'lastSource': src, 'windowHours': h, 'windowScope': win_scope,
                         'nextAllowed': _hhmm_s(nxt), 'mrs': batch, 'why': why, 'pending': [f"{q.get('run')} {_hhmm_s(util.parse_at(q.get('at')))}" for q in pend]})
    for m, (tb, srcs) in off_line.items():
        print(f"deploy plan: {m} merged into {tb}, not on {' / '.join(srcs)}: no deploy ask", file=sys.stderr)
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
            if not sr:   # 12-25: 43 MRs took its whole 30 s, and a plan without the check looked like a clean one
                print(f'deploy plan: OUT-OF-AREA not checked for {len(bm)} MR(s): crafty.py scope gave no answer', file=sys.stderr)
                for p in out_plan:   # supervise reads the JSON only
                    p['scopeUnchecked'] = len(p['mrs'])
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
