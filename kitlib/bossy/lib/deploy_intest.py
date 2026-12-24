"""deploy_intest: bossy.py deploy intest (lib/deploy_intest.py): promoted tasks whose MRs are live on a test env -> inTest.
Usage: deploy intest [-Apply] [-Quiet] [-Tasks | -Mrs | -Env [-Since]] [-Days 14] (-Env: + MRs that reached the env branches, deploy_compare.py;
 the deploy verb in deploys.py calls mark_in_test; deploys.py re-exports these names). Proof: the task's own MRs, all live: the kit
 record's, else those tagged with its id or linked in its description and comments; a subtask without a merged one: every merged MR of its parent;
 else the MRs that brought the commits an 'already fixed by <sha>' comment names. Beside a record any other merged MR that names the task only
 holds it. No proof, a check that did not finish, or a comment that says not done: it stays, one line says why.
Exit codes: 0 ok · 1 failed.

Sections: L20-688 intest"""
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
    return f' ({why}{route}; bossy.py track show -Task {task_id})'


KEPT_SCOPE, KEPT_SUBS, HELD = 'kept (its scope has no inTest status)', 'kept (follows its subtasks)', 'held (onHold)'
KEPT_WORD = 'kept (a record or comment says it is not done)'
LINK_RX = r'(?!\d+/merge_requests/)(?P<r>[\w.-]+)(?:!|/(?:-/)?merge_requests/|/pulls?/)(?P<n>\d+)'
HOLD_RX = (r"(?i)(?:\bnot|\b(?:is|are|was)n['\u2019]t)(?: (?:yet|all|fully))* (?:fixed|done|built|implemented|finished|complete|completed|promoted)\b|\bstill open\b"
           r"|\bon[- ]hold\b|\bheld\b|\bdo not (?:move|promote)\b")
FIXED_RX = r'(?i)\balready fixed\b[^\n]*?\bby (?:commits? )?(?P<s>[0-9a-f]{7,40}\b(?:(?:, and |, | and )[0-9a-f]{7,40}\b)*)'


class _Facts:
    """What the tracker and the host say about tasks, read 6 at a time and once per run; a failed read stays as its exception."""
    def __init__(self, track, role):
        self.track, self.role, self.got, self.conf = track, role, {}, config.conf()

    def rec(self, i):
        return [m for m in _ls((self.track.get(i) or {}).get('mrs')) if m]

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
        """The views of ids; for the promoted ones also what proves or holds them, their parents' too."""
        self.read('view', ids)
        up = [(i, str(v.get('parent') or '')) for i in ids for v in [self.got[('view', i)]]
              if isinstance(v, dict) and tracker.status_is(str(v.get('status') or ''), self.role, str(v.get('list') or ''))]
        self.read('view', [p for _, p in up])
        self.read('notes', [x for ip in up for x in ip])
        self.read('listed', [x for ip in up for x in (ip[:1] if self.rec(ip[0]) else ip)])

    def _listed(self, i):
        """The merged MRs tagged with the task's id in title or branch."""
        out, tag = [], f'{self.conf.tracker_tag}{i}'
        for r in _ls(self.conf.tracker_repos):
            rows = host.invoke('mr.list', {'repo': host.host_project(r, raw=True), 'search': tag, 'state': 'merged', 'per_page': 100})
            if rows is None or len(_ls(rows)) >= 100:
                raise RuntimeError(f'the merged MRs of {i} in {r} were not read' if rows is None else f'{r} has 100 or more merged MRs of {i}: the list is cut')
            out += [f"{r}!{m['iid']}" for m in _ls(rows) if m.get('iid') and re.search(r'(?<![0-9a-z])' + re.escape(tag) + r'(?![0-9a-z])', f"{m.get('title')} {m.get('source_branch')}", re.I)]
        return _uniq(out)

    def linked(self, i):
        """The MRs of known repos its description and comments name."""
        txt = '\n'.join([str((self.get('view', i) or {}).get('description') or '')] + [str(c.get('text') or '') for c in self.get('notes', i) or []])
        return _uniq([_c(f"{m['r']}!{m['n']}") for m in re.finditer(LINK_RX, txt) if config.repo_row(m['r'])])

    def parent_mrs(self, p):
        return _uniq([_c(m) for m in self.rec(p) + self.get('listed', p) + self.linked(p)])

    def family(self, info):
        """The task, its parent, its subtasks and the parent's: an MR tagged for another task proves nothing here."""
        p = str(info.get('parent') or '')
        rows = _ls(info.get('subtasks')) + (_ls((self.get('view', p) or {}).get('subtasks')) if p else [])
        return {x.lower() for x in [str(info.get('id') or ''), p] + [str(s.get('id') or '') for s in rows if isinstance(s, dict)]}

    def fixed_by(self, i):
        """'already fixed by <sha>' in the newest comment that says so -> (shas, the MRs that brought them, the shas no MR is found for)."""
        said = [m['s'] for c in reversed(self.get('notes', i) or []) for m in [re.search(FIXED_RX, str(c.get('text') or ''))] if m]
        got = {s: _mr_of_sha(s) for s in (re.findall(r'[0-9a-f]{7,40}', said[0]) if said else [])}
        return list(got), _uniq([m for m in got.values() if m]), [s for s in got if not got[s]]

    def hold(self, info, since, via):
        """The comment that says it is not done; '' when none does. A comment older than `since` (the last merge of the MRs that
        prove it) is outdated, except its own one when only the parent's MRs prove it (via)."""
        i, p = str(info.get('id') or ''), str(info.get('parent') or '')
        for t in [i] + ([p] if p else []):
            for c in reversed(self.get('notes', t) or []):
                d = str(c.get('date') or '')
                at = util.parse_at(d + 'Z' if re.fullmatch(r'[\d-]+T[\d:]+', d) else d)   # tracker.tr_date: UTC without a zone
                if at and since and at < since and not (via and t == i):
                    continue
                for s in re.split(r'(?<=[.;!?])\s+|\n+', str(c.get('text') or '')):
                    if re.search(HOLD_RX, s) and (t == i or i in s):
                        return f"""a comment{'' if t == i else ' on its parent ' + p} of {d[:10]} says: "{s.strip()[:120]}\""""
        return ''


def _mr_of_sha(sha):
    """The first MR whose merge brought commit sha, from the local checkouts ('' = none): that MR live = the commit live."""
    from bossy.lib.deploy_compare import _msg_mr
    for r in config.repos():
        co = str(r.get('checkout') or '')
        if not co or not osp.isdir(co) or util.git('cat-file', '-e', sha + '^{commit}', cwd=co).code:
            continue
        for a in (['-1', sha], ['--merges', '--ancestry-path', '--reverse', '--remotes=origin', '^' + sha]):
            r_log = util.git('log', '--format=%s%x1f%b%x1e', *a, cwd=co)
            if r_log.code:
                raise RuntimeError(f'git log of commit {sha} failed in {co}')
            for x in r_log.out.split('\x1e'):
                s, _, b = x.strip().partition('\x1f')
                if n := _msg_mr({'subject': s, 'body': b}):
                    return f"{r['name']}!{n}"
    return ''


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
    named = set()   # the promoted tasks the tracker names now
    for l in ([] if scoped or task else ['']) + lists:   # '': the whole tracker with its subtasks (a list query leaves them out)
        try:
            arr = (tracker.get_tasks(l, src_role) if l else tracker.get_tasks('', src_role, everywhere=True)) or []
        except Exception as e:
            print(f"WATCH mark-in-test: {f'list {l}' if l else 'whole tracker'} lookup failed: {e}")
            arr = []
        if not l and tracker.LIST_CUT:
            print(f"WATCH mark-in-test: the whole-tracker list of '{', '.join(_uniq(tracker.LIST_CUT))}' came cut or failed: some tasks are not checked")
            tracker.LIST_CUT.clear()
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
        cur = {'scope': scope, 'startedAt': paths.kit_stamp(), 'page': 0, 'done': [], 'left': first + rest}
    cur['page'] = int(cur.get('page') or 0) + 1
    cur_done = set(x for x in _ls(cur.get('done')))
    now_up = sorted([k for k in cand if k in named], key=lambda k: k in cur_done)   # promoted now: first in every run, a page of the sweep never hides one
    order = _uniq([k for k in first if k not in cur_done] + now_up + [k for k in _ls(cur.get('left')) + list(cand) if k in cand and k not in cur_done])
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
            out(f'SKIP  {id_}  not checked: time budget (the next run starts with it)')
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
        for s in (_ls(info.get('subtasks')) if id_ in task or id_ in mapped else []):   # a named parent: its subtasks move it, in this same probe
            sid = str(s.get('id') or '') if isinstance(s, dict) else ''
            if sid and sid not in cand and tracker.status_is(str(s.get('status') or ''), [src_role, 'failedTesting']):
                cand[sid] = {'mrs': _ls((track.get(sid) or {}).get('mrs')), 'name': str(s.get('name') or '')}
                queue.append(sid)
                first.append(sid)
        up = str(info.get('parent') or '')
        if id_ in first and up and up not in cand and not tracker.status_is(st, 'closed'):   # its parent never moves by rollup alone: judged or named here
            cand[up] = {'mrs': _ls((track.get(up) or {}).get('mrs')), 'name': ''}
            queue.append(up)
            first.append(up)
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
        subs = [] if fix or held or tracker.status_is(st, [src_role, 'closed', 'inTest', 'failedTesting']) else [
            s for s in _ls(info.get('subtasks')) if isinstance(s, dict) and not tracker.status_is(str(s.get('status') or ''), 'closed', sc)]
        ripe = bool(subs and (track.get(id_) or {}).get('done') and facts.rec(id_) and all(tracker.status_is(str(s.get('status') or ''), 'inTest', sc) for s in subs))
        if ripe:   # reopened by hand or only left behind: a person says which
            add(KEPT_SUBS, id_)
            out(f"KEPT  {id_}  status '{st}', its open subtasks are in test, its own MRs are not checked: if it is finished, crafty.py tracker status {id_} promoted (deploy intest then proves it)")
            continue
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
        mrs = fix or [m for m in cand[id_]['mrs'] if m]
        if not fix and not held and (track.get(id_) or {}).get('holdPromotion'):
            add(KEPT_WORD, id_)
            out(f"KEPT  {id_}  promotion held: {track[id_]['holdPromotion']} (bossy.py track show -Task {id_}) | {short}")
            continue
        kept, via, shas, by, lost, more = bool(mrs), '', [], [], [], []   # kept: the kit record names its MRs; more: every other one, it can hold the task, never prove it
        par = str(info.get('parent') or '') if not fix and not held else ''
        try:
            if not mrs:
                mrs = _uniq([_c(m) for m in facts.get('listed', id_) + ([] if held else facts.linked(id_))])
            if not kept and not held:
                shas, by, lost = facts.fixed_by(id_) if not facts.get('listed', id_) else ([], [], [])
                if shas:
                    mrs = [] if lost else _uniq(by + mrs)
            if not mrs and par and not shas and (mrs := facts.parent_mrs(par)):
                via = par
            if kept or held:
                more = [m for m in _uniq([_c(x) for x in facts.rec(id_) + facts.get('listed', id_) + facts.linked(id_)]) if m not in [_c(x) for x in mrs]]
        except Exception as e:
            add('unreadable', f'{id_}: {e}')
            out(f'SKIP  {id_}  not checked: {e} | {short}')
            continue
        if not mrs and not opn and held:
            add(HELD, id_)
            out(f"HELD  {id_}  status '{st}': no MRs and no open subtask to prove it live | {short}")
            continue
        if not mrs and not lost and not held and not fix:   # a parent with no MR of its own: its open subtasks prove it
            opn = [s for s in _ls(info.get('subtasks')) if isinstance(s, dict) and not tracker.status_is(str(s.get('status') or ''), 'closed', sc)]
        if not mrs and not opn:
            add('no MRs found', id_)
            why = f"no checkout or MR holds commit {', '.join(lost)} of its comment" if lost else f"none tagged with its id or linked in its description or comments{f', none on its parent {par}' if par else ''}"
            out(f'SKIP  {id_}  no MRs found: {why} | {short}')
            continue
        ready.append({'id': id_, 'short': short, 'mrs': mrs, 'fix': bool(fix), 'subs': len(opn), 'info': info, 'par': par, 'via': via, 'shas': shas, 'by': by, 'kept': kept, 'held': held, 'more': more})
    # ONE deployed probe for every task's MRs; rounds re-probe what its -TimeoutSec left
    rows_of, why_of, rnd = {}, {}, 0
    probe_end = time.time() + intest_probe_sec(budget_sec, timeout_sec, t0)

    def probe(todo):
        nonlocal rnd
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

    def closed(m):   # closed, never merged: no part of what ships
        return any(r.get('state') == 'NOT-MERGED' and str(r.get('detail')) == 'closed' for r in rows_of.get(_c(m)) or [])

    probe(_uniq([_c(m) for rd in ready for m in rd['mrs'] + rd['more']]))
    for rd in ready:   # a subtask whose own MRs were all closed: a combined MR of its parent replaced them
        if rd['par'] and not rd['via'] and not rd.get('fail') and rd['mrs'] and all(closed(m) for m in rd['mrs']):
            try:
                up = [m for m in facts.parent_mrs(rd['par']) if m not in [_c(x) for x in rd['mrs']]]
            except Exception as e:
                rd['fail'] = f"not checked: the MRs of its parent {rd['par']} were not read: {e}"
                continue
            if up:
                rd['mrs'], rd['via'] = up, rd['par']
    probe(_uniq([_c(m) for rd in ready for m in rd['mrs'] if _c(m) not in rows_of and _c(m) not in why_of]))
    if rnd > 1:
        out(f"PROBE {len(rows_of)} MR(s) checked in {rnd} round(s){f', {len(why_of)} left: ' + ', '.join(why_of) if why_of else ''}")
    ig_mr = [_c(k) for k in ((jsonio.read_state(paths.kit_path('mr-ignore')) or {}).get('mrs') or {})]
    lanes_rx, hot_t = no_test_rx(True), intest_targets()
    from pokey.lib import deployed
    moved, tag_rx = set(), util.task_tag_rx()

    def foreign(mk, rd):
        """Its branch is tagged for a task outside the family, and no kit record of the task or its parent names it."""
        if not tag_rx or mk in [_c(m) for i in (rd['id'], rd['via']) if i for m in facts.rec(i)]:
            return False
        tags = {x.group('id').lower() for r in rows_of.get(mk) or [] for x in re.finditer(tag_rx, str(r.get('source') or ''))}
        return bool(tags) and not tags & facts.family(rd['info'])

    def known(mk, rd):   # merged for sure: 'n/a' is said of a linked MR before its state is read
        return any(mk in [_c(m) for m in facts.rec(i) + facts.get('listed', i)] for i in (rd['id'], rd['via']) if i)

    up_of = {rd['id']: str(rd['info'].get('parent') or '') for rd in ready}

    def depth(i):
        n = 0
        while up_of.get(i) and n < len(up_of):
            i, n = up_of[i], n + 1
        return n
    for rd in sorted(ready, key=lambda x: -depth(x['id'])):   # deepest first: a parent follows its subtasks
        id_, short, mrs = rd['id'], rd['short'], rd['mrs']
        live, why, unprobed, lacks, beside = [], rd.get('fail'), False, [], False
        for mr in ([] if why else _uniq(mrs + rd['more'])):
            mk, extra = _c(mr), mr not in mrs
            if mk not in rows_of:
                why = why_of.get(mk) or f'{mr} not checked'
                unprobed = 'budget' in why
                break
            rows = rows_of[mk]
            try:
                if (extra or (rd['shas'] and mk not in rd['by'])) and foreign(mk, rd):   # linked beside its own
                    continue
            except Exception as e:
                why = f'not checked: {e}'
                break
            if extra and rows and all(r.get('state') == 'NO-TARGET' for r in rows):   # its repo ships to no env
                continue
            if closed(mr) or ((extra or rd['via']) and any(r.get('state') == 'NOT-MERGED' for r in rows)):   # of a parent, or beside its record, only the merged ones count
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
            pts = mr_paths(mr) if not fed else []
            # n/a everywhere is live only when no product target without a deploys[] row here owns its files (unknown files: held)
            prod = bool(product_targets) and (pts is None or any(re.search(pt.get('pathRegex', ''), p) and not any(re.search(pt.get('targetRegex', ''), d['target']) for d in deps)
                                                                  for pt in product_targets for p in pts))
            pts = pts or []
            if not fed and not ok and tst and not [r for r in tst if r.get('state') != 'N/A'] and not prod:
                live.append(f'{mr} n/a on every test target')
                continue
            if fed:
                missing = [t for t in fed if not any(r.get('target') == t for r in ok) and not (dm and rec_of.get(f'{mk}|{t}'))]
                need = [f'^{re.escape(t)}$' for t in missing]
                if not missing:
                    live.append(f"{mr} on {'+'.join(fed)}")
                    continue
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
                live.append(f"{mr} on {'+'.join(r.get('target') for r in ok)}")
                continue
            r0 = next((r for r in rows if r.get('state') not in ('DEPLOYED', 'N/A') and (not need or any(re.search(n, str(r.get('target') or '')) for n in need))), None)
            gap = f"{mr} not live on: {', '.join(missing) if missing else 'a test env'}" + (f" ({r0.get('state')}: {r0.get('detail')})" if r0 else '')
            if '!' not in mk:
                gap = f'{mr} names no repo (bossy.py track remove -Task {id_} -Mrs {mr}, then track add -Mrs <repo>!{mr})'
            lacks.append(gap)
        if lacks:   # every MR that is missing, each with its env
            beside = any(x.split()[0] in rd['more'] and x.split()[0] not in mrs for x in lacks)
            way = f' (only mentioned, no part of it: crafty.py tracker status {id_} inTest -Deployed <env>)' if beside else ''
            why, unprobed = '; '.join(lacks) + way, False
        live = [x for x in live if not mrs or x.split()[0] in mrs]   # its own MRs prove it, the others only hold it
        if not why and not live and rd['subs']:   # a held parent with no MRs: its open subtasks, all in test, prove it
            live = [f"{rd['subs']} open subtask(s) in test" if rd['held'] else 'its open subtasks in test']
        if not why and not live:
            why = (f'its only MRs are closed and ignored (bossy.py track remove -Task {id_} -Mrs <ref>)' if all(_c(m) in ig_mr for m in mrs)
                   else f"no merged MR: {', '.join(mrs)} {'not merged' if rd['via'] else 'closed'}")
        if not why and not rd['fix'] and not rd['held']:
            try:
                ref = lambda x: _c(x.split()[0])
                proof = live if not mrs else [x for x in live if (ref(x) in rd['by'] and ' n/a on ' not in x if rd['shas']
                                                                  else not foreign(ref(x), rd) and (' n/a on ' not in x or known(ref(x), rd)))]
                since = max((t for x in proof for r in rows_of.get(ref(x)) or [] for t in [util.parse_at(r.get('mergedAt'))] if t), default=None)
                hold = facts.hold(rd['info'], since, bool(rd['via']))
                if not proof or (rd['shas'] and len(proof) < len(rd['by'])):
                    why = f"no proof: {'; '.join(live)}: {'its commit is on no test env' if rd['shas'] else 'MR(s) of another task, or only linked and not deployed anywhere'}"
                elif hold:
                    add(KEPT_WORD, id_)
                    out(f"KEPT  {id_}  live ({f'by its parent {via}: ' if (via := rd['via']) else ''}{'; '.join(live)}) but {hold} | {short}")
                    continue
            except Exception as e:
                why = f'not checked: {e}'
        if rd['via']:
            why, live = why if beside else why and f"by its parent {rd['via']}: {why}", [f"by its parent {rd['via']}: {'; '.join(live)}"]
        elif rd['shas'] and not why:
            live = [f"already fixed by {', '.join(rd['shas'])}: {'; '.join(live)}"]
        if unprobed:
            add('not checked (time budget)', id_)
            unpr.append(id_)
            out(f'WAIT  {id_}  not checked: {why}')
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
        from crafty.lib import task_items
        info, isc = rd['info'], str(rd['info'].get('list') or '')
        info = {**info, 'subtasks': [{**x, 'status': tracker.resolve_status('inTest', isc)} if x.get('id') in moved else x for x in _ls(info.get('subtasks')) if isinstance(x, dict)]}
        lag = [f"{x.get('id')} '{x.get('status')}'" for x in info['subtasks'] if not tracker.status_is(str(x.get('status') or ''), ['closed', 'inTest'], isc)]
        left = f"{'; live: ' + '; '.join(live) if mrs else ''}; not in test: {', '.join(lag)}: a person decides" if lag else ''
        if lag and not task_items.open_subtasks(info):   # a held or unknown subtask: the tracker rule would let the parent go
            add(KEPT_SUBS, id_)
            out(f'KEPT  {id_}  it follows its open subtask(s){left} | {short}')
            continue
        kw = '' if apply else keep_why(info)
        if kw:   # the dry run says what -Apply does (12-21: MARK here, KEPT under -Apply)
            add(KEPT_SCOPE if 'has no inTest status' in kw else KEPT_SUBS, id_)
            out(f"KEPT  {id_}  would keep it: {kw}{left if 'open subtask' in kw else ''} | {short}")
            continue
        if not apply:
            add('would move to in test (no -Apply)', id_)
            moved.add(id_)
            out(f"MARK  {id_}  would set in test ({'; '.join(live)}) | {short}")
            if stale:
                out(stale + 'not moved (no -Apply)')
            continue
        try:
            r = str(tracker.set_status(id_, 'inTest', '', 'deploy-intest') or '')
            mm = re.match(r'^SKIPPED: (.*)', r)
            if mm:
                add(KEPT_SCOPE if 'has no inTest status' in mm.group(1) else KEPT_SUBS, id_)
                out(f"KEPT  {id_}  {mm.group(1)}{left if 'open subtask' in mm.group(1) else ''} | {short}")
                if stale:
                    out(stale + mm.group(1))
                continue
            add('moved to in test', id_)
            moved.add(id_)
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
            if all(str(s.get('id')) in moved or tracker.status_is(str(s.get('status') or ''), ['closed', 'inTest']) for s in _ls(facts.get('view', h).get('subtasks'))):
                ln = re.sub(r'open subtask\(s\) not in test: .*(?= \| )', 'its open subtasks are in test now, the next run checks its own MRs', ln)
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
        [KEPT_SCOPE, KEPT_SUBS, KEPT_WORD, HELD, 'not deployed yet', 'no MRs found', 'not checked (time budget)', 'blocked', 'unreadable', 'deleted in the tracker']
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
