"""deploy_intest: bossy.py deploy intest (lib/deploy_intest.py): promoted tasks whose MRs are live on a test env -> inTest.
Usage: deploy intest [-Apply] [-Quiet] [-Tasks | -Mrs | -Env [-Since]] [-Days 14] (-Env: + MRs that reached the env branches, deploy_compare.py;
 the deploy verb in deploys.py calls mark_in_test; deploys.py re-exports these names). A promoted task moves on its own recorded, else tagged
 or linked MRs, all live; a subtask without one: on its parent's merged MRs; a parent without one: on its subtasks. Any other merged MR that
 names it only holds it; a person's comment after the last merge, a record hold or a check that did not finish: it stays, one line says why.
Exit codes: 0 ok · 1 failed.

Sections: L19-635 intest"""
import datetime, json, re, sys, time
import os.path as osp
from concurrent.futures import ThreadPoolExecutor

from _kit import clock, config, host, jsonio, log, params, paths, tracker
from _kit.config import uniq as _uniq
from bossy.lib import util
from bossy.lib.deploys import Child, _c, _cursor_hash, _ls, _rows, intest_targets, mr_changes, mr_deploy_targets, mr_target_branch, no_test_rx


# ---- intest: promoted tasks live on a test env -> inTest
def track_blocker(task_id, trk=None, status='', opn=()):
    """Why a tracked task is not promoted yet, as ' (<why>; track ...)' from its track record and open subtasks; '' when untracked."""
    o = ((trk if trk is not None else jsonio.read_tracking()) or {}).get('tasks', {}).get(task_id)
    if not isinstance(o, dict):
        return ' (not tracked: bossy.py track add -Task ' + task_id + ')'
    mrs = [m for m in _ls(o.get('mrs')) if m]
    subs = ', '.join(f"{s.get('id')} '{s.get('status')}'" for s in opn)
    why = (f"promotion held: {o['holdPromotion']}" if o.get('holdPromotion') else f'it follows its {len(opn)} open subtask(s): {subs}' if opn
           else 'no MRs tracked (fix MRs: track add)' if not mrs
           else f'failed testing, no fix MR marked (track add -Task {task_id} -Mrs <fix MR>)' if tracker.status_is(status, 'failedTesting') and not any(_ls(o.get('routedMrs')))
           else str(o.get('lagLine') or '') or ('all MRs merged, promotion pending' if o.get('mergedSeenAt') else f"open MR(s): {', '.join(mrs)}"))
    rts = [str(x.get('to')) for x in _ls(o.get('routes')) if isinstance(x, dict) and x.get('to')]
    route = f"; routed to {', '.join(rts)}, no fix MR yet" if rts and not any(_ls(o.get('routedMrs'))) else ''
    return f' ({why}{route}; bossy.py track show {task_id})'


KEPT_WORD = 'kept (its record holds it)'
KEPT_SCOPE, KEPT_SUBS, HELD = 'kept (its scope has no inTest status)', 'kept (follows its subtasks)', 'held (onHold)'
FOLLOWS = 'not set to inTest: it follows its '
LINK_RX = r'(?!\d+/merge_requests/)(?P<r>[\w.-]+)(?:!|/(?:-/)?merge_requests/|/pulls?/)(?P<n>\d+)'


class _Facts:
    """What the tracker and the host say about tasks, read 6 at a time and once per run; a failed read stays as its exception."""
    def __init__(self, track, role):
        self.track, self.role, self.got, self.conf = track, role, {}, config.conf()

    def rec(self, i):
        return _uniq([_c(m) for m in _ls((self.track.get(i) or {}).get('mrs')) if m])

    def read(self, kind, ids):
        ids = [i for i in _uniq(ids) if i and (kind, i) not in self.got]

        def one(i):
            try:
                return {'view': tracker.get_task, 'notes': tracker.get_comments, 'listed': self._listed}[kind](i)
            except Exception as e:
                return e
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.got.update(zip([(kind, i) for i in ids], pool.map(one, ids)))

    def get(self, kind, i):
        self.read(kind, [i])
        v = self.got[(kind, i)]
        if isinstance(v, Exception):
            raise v
        return v

    def load(self, ids):
        """The views of ids; for the promoted ones what proves or holds them too."""
        self.read('view', ids)
        up = [(i, str(v.get('parent') or '')) for i in ids for v in [self.got[('view', i)]]
              if isinstance(v, dict) and tracker.status_is(str(v.get('status') or ''), self.role, str(v.get('list') or ''))]
        for kind in ('view', 'notes', 'listed'):
            self.read(kind, [x for ip in up for x in ip])

    def _listed(self, i):
        """The merged MRs tagged with the task's id in title or branch."""
        out, tag = [], f'{self.conf.tracker_tag}{i}'
        for r in _ls(self.conf.tracker_repos):
            rows = host.invoke('mr.list', {'repo': host.host_project(r, raw=True), 'search': tag, 'state': 'merged', 'per_page': 100})
            if rows is None or len(_ls(rows)) >= 100:
                raise RuntimeError(f'the merged MRs of {i} in {r} were not read' if rows is None else f'{r} has 100 or more merged MRs of {i}: the list is cut')
            out += [_c(f"{r}!{m['iid']}") for m in _ls(rows) if m.get('iid') and re.search(r'(?<![0-9a-z])' + re.escape(tag) + r'(?![0-9a-z])', f"{m.get('title')} {m.get('source_branch')}", re.I)]
        return _uniq(out)

    def linked(self, i):
        """The MRs of known repos its description and comments name."""
        txt = '\n'.join([str((self.get('view', i) or {}).get('description') or '')] + [str(c.get('text') or '') for c in self.get('notes', i) or []])
        return _uniq([_c(f"{m['r']}!{m['n']}") for m in re.finditer(LINK_RX, txt) if config.repo_row(m['r'])])

    def named(self, i):
        return _uniq(self.rec(i) + self.get('listed', i) + self.linked(i))

    def person_said(self, ids, since):
        """The date of the newest comment no kit record knows, later than `since` (None: any); '' = none."""
        for i in ids:
            kit = {str(v) for v in ((jsonio.read_state(paths.task_file(i)) or {}).get('comments') or {}).values()}
            tracker.clear_memo(i)   # one written while this run probed counts too
            for c in reversed(tracker.get_comments(i)):
                d = str(c.get('date') or '')
                at = util.parse_at(d + 'Z' if re.fullmatch(r'[\d-]+T[\d:.]+', d) else d)   # tracker.tr_date: UTC without a zone
                if str(c.get('id') or '?') not in kit and not (at and since and at <= since):
                    return d[:16] or 'no date'
        return ''


def merged_state(mr):
    """The MR's (state, merge time), asked live: 'n/a' and 'no target' are said of a linked MR before its state is read."""
    r, _, n = mr.rpartition('!')
    h = host.invoke('mr.get', {'repo': host.host_project(r.split('/')[-1], raw=True), 'n': n}, no_memo=True) or {}
    if not h.get('state'):
        raise RuntimeError(f'{mr}: the host did not say its state')
    return str(h['state']), util.parse_at(h.get('merged_at'))


def keep_why(info):
    """Why tracker set_status would keep a live task out of inTest ('' = it moves): the dry run's KEPT line."""
    from crafty.lib import task_items as ti
    sc = str(info.get('list') or '')
    if sc and not ti.role_names('inTest', sc):
        return f'scope {sc} has no inTest status (step skipped; crafty.py tracker roles {sc})'
    opn = ti.open_subtasks(info)
    keys = [ti.tracker_status_key(str(s.get('status') or ''), sc) for s in opn]
    if opn and ti.parent_status_target(ti.tracker_status_key(str(info.get('status') or ''), sc), keys) != 'inTest':
        return f'{FOLLOWS}{len(opn)} open subtask(s)'
    return ''


def intest_probe_sec(budget_sec, timeout_sec, start):
    """Compute bounded probe timeout in seconds from budget headroom (floor: one round; unbudgeted: 10x round)."""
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
    named = set()
    for l in ([] if scoped or task else ['']) + lists:   # '': the whole tracker with its subtasks (a list query leaves them out)
        try:
            arr = (tracker.get_tasks(l, src_role) if l else tracker.get_tasks('', src_role, everywhere=True)) or []
        except Exception as e:
            print(f"WARNING: mark-in-test: {f'list {l}' if l else 'whole tracker'} lookup failed: {e}", file=sys.stderr)
            arr = []
        for t in arr:
            named.add(t.get('id'))
            if t.get('id') not in cand:
                cand[t['id']] = {'mrs': _ls((track.get(t['id']) or {}).get('mrs')), 'name': t.get('name') or ''}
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
        rest.sort(key=lambda k: util.parse_at((track.get(k) or {}).get('doneAt')) or clock.MIN, reverse=True)
        rest.sort(key=lambda k: k not in named)   # promoted now: first
        cur = {'scope': scope, 'startedAt': paths.kit_stamp(), 'page': 0, 'done': [], 'left': first + rest}
    cur['page'] = int(cur.get('page') or 0) + 1
    cur_done = set(x for x in _ls(cur.get('done')))
    order = _uniq([k for k in first + _ls(cur.get('left')) + list(cand) if k in cand and k not in cur_done])
    first = [k for k in first if k not in cur_done]
    cand = {k: cand[k] for k in order}
    product_targets, repos = _ls(config.value('productTargets', [])), config.repos()
    rec_of = {}
    for x in log.read_log(['deploy-log'], log.ALL):
        for m in _ls(x.get('mrs')):
            rec_of[f"{_c(m)}|{x.get('target')}"] = 1

    def mr_paths(mr):
        """The MR's new paths; None when the lookup failed or the list is cut (a cut list proves no path absent)."""
        ch = mr_changes(_c(mr))
        got = [x.get('new_path') for x in _ls(ch.get('changes')) if isinstance(x, dict) and x.get('new_path')]
        return None if not got or ch.get('overflow') or len(got) >= 100 else got

    gone, tally, ready, held_out = [], {}, [], {}

    def add(outcome, detail):
        tally.setdefault(outcome, []).append(detail)

    n_it, chk, unpr, queue, facts = 0, [], [], list(cand), _Facts(track, src_role)
    for id_ in queue:
        n_it += 1
        if budget_sec and id_ not in first and n_it > len(first) + 1 and time.time() - t0 > 0.6 * budget_sec:
            add('not checked (time budget)', id_)
            out(f'WAIT  {id_}  not checked: time budget (the next run starts with it)')
            continue
        prog(f'task {n_it}/{len(cand)} {id_}')
        chk.append(id_)
        if ('view', id_) not in facts.got:
            facts.load(queue[n_it - 1:n_it + 17])
        try:
            info = facts.get('view', id_)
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
            from crafty.lib import task_items as ti
            opn = [s for s in _ls(info.get('subtasks')) if isinstance(s, dict) and not tracker.status_is(str(s.get('status') or ''), 'closed', sc)]   # a parent follows its open subtasks
            on = _ls(o.get('liveOn')) if o.get('done') and not o.get('holdPromotion') and not opn and not tracker.status_is(st, ['closed', 'inTest', 'failedTesting']) else []
            out(f"LIVE  {id_}  status '{st}', every MR live on {', '.join(on)}, not {src_role}{track_blocker(id_, {'tasks': track}, st)}" if on else
                f"SKIP  {id_}  status '{st}', not {src_role}{track_blocker(id_, {'tasks': track}, st, ti.open_subtasks(info)) if not tracker.status_is(st, ['closed', 'inTest']) else ''}")
            continue
        name = info.get('name') or cand[id_]['name'] or ''
        short = name[:70]
        if not fix and not held:   # promoted
            par, subs = str(info.get('parent') or ''), [x for x in _ls(info.get('subtasks')) if isinstance(x, dict)]
            try:
                own, via, names = facts.rec(id_) or facts.get('listed', id_) or facts.linked(id_), '', facts.named(id_)
                if not own and not subs and par:
                    own, via = facts.named(par), par
            except Exception as e:
                add('not checked', id_)
                out(f'WAIT  {id_}  not checked: {e} | {short}')
                continue
            if (track.get(id_) or {}).get('holdPromotion'):   # its own; a parent's keeps only the parent
                add(KEPT_WORD, id_)
                out(f"KEPT  {id_}  promotion held: {track[id_]['holdPromotion']} (bossy.py track show {id_}) | {short}")
                continue
            if not own and not subs:
                add('no MRs found', id_)
                out(f"SKIP  {id_}  no MRs found: none recorded, tagged with its id or linked{f', none on its parent {par}' if par else ''} | {short}")
                continue
            ready.append({'id': id_, 'short': short, 'mrs': _uniq(own + names), 'own': own, 'via': via, 'subs': subs, 'info': info, 'par': par})
            continue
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
    # ONE deployed probe for every task's MRs; rounds re-probe what its -TimeoutSec left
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

    def judge(mr, strict=False):
        """One checked MR -> (where it is live, why it is not). strict: every env it feeds must say live now, a deploy record or n/a proves nothing."""
        mk = _c(mr)
        rows = rows_of[mk]
        ok = [r for r in rows if r.get('state') == 'DEPLOYED' and not re.search(lanes_rx, str(r.get('target') or ''), re.I)]
        hot = _uniq([str(r.get('target')) for r in rows if r.get('state') == 'DEPLOYED' and r.get('target') in hot_t])
        if hot:   # live on a deploys[].inTest target (a critical pick): enough, whatever else it feeds
            return f"{mr} on {'+'.join(hot)}", None
        bad = [r for r in rows if r.get('state') not in ('DEPLOYED', 'N/A') and not re.search(lanes_rx, str(r.get('target') or ''), re.I)] if strict else []
        if strict and (bad or not ok):
            return '', f"{mr} not live on: {'; '.join(_uniq([(str(r.get('target') or '') or 'a test env') + f" ({r.get('state')}: {r.get('detail')})" for r in bad])) or 'any test env'}"
        missing, matched, need = [], False, []
        rn = mk.split('!')[0].split('/')[-1]
        rp = next((r for r in repos if r.get('name') == rn), {})
        deps = [d for d in _ls(rp.get('deploys')) if d.get('target') and not re.search(lanes_rx, d['target'], re.I)]
        pathy = [d for d in deps if d.get('from') or deployed.deploy_paths(d)]
        tb = mr_target_branch(mr, None) if (len([d for d in deps if d.get('branch')]) >= 2 or pathy) else None
        dm = bool(tb and any(d.get('branch') == tb for d in deps))
        fed = [t for t in mr_deploy_targets(mr, repos) if t in [d['target'] for d in deps]] if (dm or pathy) else []
        tst = [r for r in rows if not re.search(lanes_rx, str(r.get('target') or ''), re.I)]
        pts = mr_paths(mr) if not fed else []
        # n/a everywhere is live only when no product target without a deploys[] row here owns its files (unknown files: held)
        prod = bool(product_targets) and (pts is None or any(re.search(pt.get('pathRegex', ''), p) and not any(re.search(pt.get('targetRegex', ''), d['target']) for d in deps)
                                                              for pt in product_targets for p in pts))
        pts = pts or []
        if not fed and not ok and tst and not [r for r in tst if r.get('state') != 'N/A'] and not prod:
            return f'{mr} n/a on every test target', None
        if fed:
            missing = [t for t in fed if not any(r.get('target') == t for r in ok) and not (dm and not strict and rec_of.get(f'{mk}|{t}'))]
            need = [f'^{re.escape(t)}$' for t in missing]
            if not missing:
                return f"{mr} on {'+'.join(fed)}", None
            matched = True
        for pt in ([] if fed else product_targets):
            if any(re.search(pt.get('pathRegex', ''), p) for p in pts):
                matched = True
                if not any(re.search(pt.get('targetRegex', ''), str(r.get('target') or '')) for r in ok):
                    missing.append(pt.get('label'))
                    need.append(pt.get('targetRegex'))
        if not matched and not ok:
            missing.append('any test env')
        if ok and not missing:
            return f"{mr} on {'+'.join(r.get('target') for r in ok)}", None
        r0 = next((r for r in rows if r.get('state') not in ('DEPLOYED', 'N/A') and (not need or any(re.search(n, str(r.get('target') or '')) for n in need))), None)
        return '', f"{mr} not live on: {', '.join(missing) if missing else 'a test env'}" + (f" ({r0.get('state')}: {r0.get('detail')})" if r0 else '')

    def promoted(rd):
        """A promoted task -> (its proof, why it stays, the check did not finish)."""
        id_, live, lacks, undone, since, tag_rx = rd['id'], [], [], [], None, util.task_tag_rx()
        mine = {x.lower() for x in [id_, rd['par']] + [str(x.get('id') or '') for x in rd['subs']] if x}
        for mr in rd['mrs']:
            if mr not in rows_of:
                undone.append(why_of.get(mr) or f'{mr} not checked')
                continue
            rows, own = rows_of[mr], mr in rd['own']
            unsaid = all(r.get('state') in ('N/A', 'NO-TARGET') for r in rows)
            st, when = merged_state(mr) if unsaid else (next((str(r.get('detail')) for r in rows if r.get('state') == 'NOT-MERGED'), 'merged'), None)
            if st == 'closed' or (st != 'merged' and (rd['via'] or not own)):   # ships nothing; of its parent, or beside its own ones, only the merged count
                continue
            if st != 'merged':
                lacks.append(f'{mr} not merged ({st})')
            elif unsaid and rows and not all(': merged into ' in str(r.get('detail')) for r in rows):
                if not any(r.get('state') == 'N/A' for r in rows):   # its repo ships to production only: neither proof nor hold
                    continue
                at, no = judge(mr)   # main's rule: n/a on every test target, unless a product target with no deploys[] row owns its files
                if no:
                    lacks.append(no)
                elif mr in facts.rec(id_) + facts.get('listed', id_):   # a merely linked one proves nothing
                    live.append(at)
                    since = max([t for t in (since, when) if t], default=None)
            else:
                at, no = judge(mr, True)
                tags = {x.group('id').lower() for r in rows for x in re.finditer(tag_rx, str(r.get('source') or ''))} if tag_rx else set()
                if no:
                    lacks.append(no)
                elif own and (mr in facts.rec(id_) or not tags or tags & mine):   # one tagged for another task proves nothing here
                    live.append(at)
                    since = max([t for t in [since] + [util.parse_at(r.get('mergedAt')) for r in rows] if t], default=None)
        if undone or lacks:
            return live, '; '.join((['not checked: ' + ', '.join(undone)] if undone else []) + lacks), bool(undone)
        sc = str(rd['info'].get('list') or '')
        lag = [f"{x.get('id')} '{x.get('status')}'" for x in rd['subs'] if not tracker.status_is(str(x.get('status') or ''), ['closed', 'inTest'], sc)]
        if lag:
            return live, f"{FOLLOWS}{len(lag)} open subtask(s), not in test: {', '.join(lag)}{'; live: ' + '; '.join(live) if live else ''}", False
        if not live and (rd['own'] or not rd['subs']):
            return live, f"no proof: none of {', '.join(rd['own'])} is merged, its own and live on a test env", False
        said = facts.person_said([id_] + ([rd['via']] if rd['via'] else []), since)
        if said:
            env = next((x.split(' on ')[-1].split('+')[0] for x in live if ' n/a on ' not in x), '<env>')
            return live, (f"a person commented {'after the merge' if since else 'and no merge of its own is known'} ({said}): look, then move by hand: "
                          f'crafty.py tracker status {id_} inTest -Deployed {env}'), False
        return live or ['every subtask in test or closed'], '', False

    for rd in ready:
        id_, short, mrs = rd['id'], rd['short'], rd['mrs']
        live, why, unprobed = [], None, False
        if 'own' in rd:
            try:
                live, why, unprobed = promoted(rd)
            except Exception as e:
                live, why, unprobed = [], f'not checked: {e}', True
            if rd['via'] and (why or live):
                why, live = why and f"by its parent {rd['via']}: {why}", [f"by its parent {rd['via']}: {'; '.join(live)}"]
        for mr in ([] if 'own' in rd else mrs):
            mk = _c(mr)
            if mk not in rows_of:
                why = why_of.get(mk) or f'{mr} not checked'
                unprobed = 'budget' in why
                break
            if mk in ig_mr and any(r.get('state') == 'NOT-MERGED' and str(r.get('detail')) == 'closed' for r in rows_of[mk]):
                continue
            at, why = judge(mr)
            if why:
                break
            live.append(at)
        if not why and not live and rd['subs']:   # a held parent with no MRs: its open subtasks, all in test, prove it
            live = [f"{rd['subs']} open subtask(s) in test"]
        if not why and not live:
            why = f'its only MRs are closed and ignored (bossy.py track remove -Task {id_} -Mrs <ref>)'
        if unprobed:
            add('not checked (time budget)', id_)
            unpr.append(id_)
            out(f"WAIT  {id_}  {'' if 'own' in rd else 'not checked: '}{why} | {short}")
            continue
        if why and why.startswith(FOLLOWS):
            add(KEPT_SUBS, id_)
            out(f"KEPT  {id_}  {'' if apply else 'would keep it: '}{why} | {short}")
            continue
        if why:
            add('not deployed yet', id_)
            out(f'WAIT  {id_}  {why} | {short}')
            continue
        now_t = jsonio.read_state(paths.task_file(id_)) or {}
        late = [m for m in _ls((now_t.get('track') if isinstance(now_t.get('track'), dict) else jsonio.read_tracking()['tasks'].get(id_) or {}).get('mrs'))
                if _c(m) not in {_c(x) for x in _ls((track.get(id_) or {}).get('mrs'))}]
        hold = ((now_t.get('track') or {}) if isinstance(now_t.get('track'), dict) else {}).get('holdPromotion')
        if 'own' in rd and hold:   # set while this run probed
            add(KEPT_WORD, id_)
            out(f'KEPT  {id_}  promotion held: {hold} | {short}')
            continue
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
        [KEPT_SCOPE, KEPT_SUBS, KEPT_WORD, HELD, 'not deployed yet', 'no MRs found', 'not checked', 'not checked (time budget)', 'blocked', 'unreadable', 'deleted in the tracker']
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
