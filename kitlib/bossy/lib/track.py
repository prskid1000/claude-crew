"""track: task <-> MRs; promoted once all merge (bossy.py track + lib/track.py).
Usage: bossy.py track add -Task -Mrs [-MergeAfter] [-Discover] [-HoldPromotion] [-Area] | run [-Detail] | show|status [-Task] | ignore -Mrs -Reason
  | rollup | forget-item | links | markers | remove -Task -Mrs [-Reason] | route -From -To [-Items] [-Mrs] | -Rebuild [-Force]
  Library: run_track(action, **flags) -> lines (outcomes, supervise); task_of_mr, norm_ref, find_task_mrs, task_mr_branches.
Exit codes: 0 ok · 1 track: <problem> · 2 usage.
Sections: L16-103 helpers · L106-179 refs · L182-1498 track · L1501-1555 rebuild · L1558-1572 verb"""
import contextlib, datetime, glob, io, os, re, sys, time
import os.path as osp
from typing import Literal, Optional

from _kit import cli, config, host, jsonio, log, markdown, os_, paths, proc, stops, tracker
from _kit.clock import stored as _stamp
from bossy.lib import util


# ---- helpers: project paths, a task's MRs and their target branches
def proj_path(repo):
    """Normalize a repo reference to `'group/repo'`, prepending the configured git host group if bare."""
    if '/' in str(repo or ''):
        return repo
    g = config.conf().git_host_group
    return f'{g}/{repo}' if g else None


_PROVEN = {}   # (project, head, its branch, target) -> (when, conflict)


def conflicts(h, proj):
    """The host's conflict flag, proven in the clone: the host keeps an old answer until a merge asks again. No clone, or git cannot say: the flag counts."""
    if not (h.get('has_conflicts') or h.get('detailed_merge_status') == 'conflict'):
        return False
    k = (proj, h.get('sha'), h.get('source_branch'), h.get('target_branch'))
    if k not in _PROVEN or time.time() - _PROVEN[k][0] > 90:   # param-ok: one proof a run, as host.invoke's memo
        _PROVEN[k] = (time.time(), _conflicts(h, proj))
    return _PROVEN[k][1]


def _conflicts(h, proj):
    d, src, to = str((config.repo_row(proj.split('/')[-1]) or {}).get('checkout') or ''), h.get('sha'), h.get('target_branch')
    if not (src and to and osp.isdir(d)) or util.git('fetch', '-q', 'origin', to, *[x for x in [h.get('source_branch')] if x], cwd=d, timeout=60).code:
        return True
    return util.git('merge-tree', '--write-tree', '--no-messages', f'origin/{to}', src, cwd=d).code != 0


def opened_at(refs):
    """When the first of these MRs was opened at the host; None: one of them was not read."""
    at = []
    for ref in refs:
        repo, _, n = str(ref).rpartition('!')
        try:
            at.append(util.parse_at((host.invoke('mr.get', {'repo': proj_path(repo), 'n': n}) or {}).get('created_at')))
        except Exception:
            return None
    return min(at).astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if at and all(at) else None


def is_revert(title, task=''):
    """An MR that takes a change out (the host's Revert button), of this task when one is named; the revert of a revert brings it back."""
    if task and not re.search(f"(?i){re.escape(f'{config.conf().tracker_tag}{task}')}(?![A-Za-z0-9])", str(title or '')):
        return False   # another task's change taken out: this task's own work
    m = re.match(r'(?i)(?:draft:\s*)?((?:revert\s+")+)', str(title or '').strip())
    return bool(m) and len(re.findall(r'(?i)revert', m[1])) % 2 == 1


def find_task_mrs(task, repos=None, recent=False, partial=False, undone=None):
    """Find open or merged MRs whose title or source branch contains the tagged task id (`-> ['repo!n', ..]`);
    recent: only the repo's newest 100 (one memoised list for every task: a rediscovery finds new MRs there, no search per task).
    None: a list was not read, so an MR may be missing (partial: what was read). A revert is none of them: it goes to the list undone."""
    c = config.conf()
    tagged = f'{c.tracker_tag}{task}'
    rx = re.compile(f'(?i){re.escape(tagged)}(?![A-Za-z0-9])')
    out, lists = [], []
    for r in (c.tracker_repos if repos is None else repos) or []:   # the shared lists first: one lost ends it before any search per task
        pp = proj_path(r)
        newest = host.invoke('mr.list', {'repo': pp, 'state': 'all', 'per_page': 100}) if pp else []
        if newest is None and not partial:
            return None
        if pp:
            lists.append((r, pp, newest or []))
    for r, pp, newest in lists:
        rows = [] if recent else host.invoke('mr.list', {'repo': pp, 'search': tagged, 'searchIn': 'title', 'state': 'all', 'per_page': 50})
        if rows is None and not partial:
            return None
        rows = [m for m in [*(rows or []), *newest] if m and rx.search(f"{m.get('source_branch') or ''} {m.get('title') or ''}")]   # a search for one id finds the longer ids that start with it too
        for m in rows:
            if m and m.get('iid') and m.get('state') != 'closed':
                (([] if undone is None else undone) if is_revert(m.get('title'), task) else out).append(f"{r}!{m['iid']}")
    return list(dict.fromkeys(out))


def task_mr_branches(tasks):
    """Collect target branches for prior MRs matching `tasks` (`-> [{ref, repo, branch}]`)."""
    refs = list(dict.fromkeys(x for t in dict.fromkeys(t for t in tasks if t) for x in find_task_mrs(t, partial=True)))
    out = []
    for ref in refs:
        m = re.fullmatch(r'(?P<r>[^!]+)!(?P<i>\d+)', str(ref))
        pp = proj_path(m['r']) if m else None
        if not m or not pp:
            continue
        mr = host.invoke('mr.get', {'repo': pp, 'n': m['i']}) or {}
        if isinstance(mr, dict) and mr.get('target_branch'):
            out.append({'ref': ref, 'repo': m['r'], 'branch': str(mr['target_branch'])})
    return out


# ---- refs: one stored ref per MR; an MR's task
def _uniq(xs):
    return list(dict.fromkeys(x for x in xs if x))


_member = jsonio.member


norm_ref = host.norm_ref


MR_REF = re.compile(r'[\w./-]+!\d+')
_ROUTE_LIVE = {}


def run_known(waves, to):
    """A run: its waves/<run>.json, or a launch record of it (a run launched minutes ago has no wave file yet: never a task id)."""
    if osp.exists(osp.join(waves, f'{to}.json')):
        return True
    d = paths.kit_path('launches')
    leaf = re.sub(r'[^\w.-]', '_', str(to))   # launch.py self_launch_file's name form
    return bool(to) and any((jsonio.read_json(f) or {}).get('run') == to for f in glob.glob(osp.join(glob.escape(d), f'*{glob.escape(leaf)}*.json')))


def route_target_live(waves, rt):
    """A route's target still exists: a run (run_known), or a task the tracker reads (one read per process)."""
    to = str(rt.get('to') or '')
    if rt.get('kind') == 'run' or run_known(waves, to):
        return run_known(waves, to)
    if to not in _ROUTE_LIVE:
        try:
            v = tracker.get_task(to) or {}
            _ROUTE_LIVE[to] = bool(v.get('name') or v.get('status'))
        except Exception as e:   # unreadable now (auth, network): not called gone
            _ROUTE_LIVE[to] = not tracker.task_gone(e)
    return _ROUTE_LIVE[to]


def mr_head(ref):
    """The MR behind a stored ref as the host gives it; {}: not read."""
    m = re.fullmatch(r'(?P<repo>[\w./-]+)!(?P<iid>\d+)', str(ref or ''))
    proj = proj_path(m['repo']) if m else None
    mr = host.invoke('mr.get', {'repo': proj, 'n': m['iid']}) if proj else None
    return mr if isinstance(mr, dict) else {}


def mr_named(ref):
    """The MR behind a stored ref was read and has a title (an unread MR never counts as naming no task)."""
    return bool(mr_head(ref).get('title'))


def task_of_mr(ref):
    """Extract the tagged task id from an MR's title or source branch, or return ''."""
    m = re.fullmatch(r'(?P<repo>[\w./-]+)!(?P<iid>\d+)', str(ref or ''))
    if not config.conf().tracker_tag or not m:
        return ''
    proj = proj_path(m['repo'])
    if not proj:
        return ''
    mr = host.invoke('mr.get', {'repo': proj, 'n': m['iid']}) or {}
    rx = util.task_tag_rx()
    for s in (mr.get('title'), mr.get('source_branch')) if isinstance(mr, dict) else ():
        hit = re.search(rx, str(s or '')) if rx else None
        if hit:
            return util.norm_task(hit.group('id'))
    return ''


def _mins(v):
    return util.minutes_since(v, missing=1e9)


class _Fail(Exception):
    pass


# ---- track: the verb's body; returns its lines (Fail -> cli.Stop 'track: ...' exit 1)
DONE_FIELDS = ('doneAt', 'liveOn', 'liveCheckedAt', 'qaCovered', 'kept')
ROUND_FIELDS = (*DONE_FIELDS, 'mergedSeenAt', 'allMergedAt', 'lagAt', 'lagLine')   # a reopened task starts its clocks again
_FLAGS = {'since': '', 'reason': '', 'from': '', 'to': '', 'item': [], 'rebuild': False, 'force': False, 'task': '', 'mrs': [], 'onmerged': 'promoted',
          'quiet': False, 'discover': False, 'mergeafter': [], 'wave': '', 'detail': False, 'holdpromotion': None, 'status': False, 'all': False,
          'apply': False, 'area': '', 'stream': False}


def retire_fix(task):
    """Fix MRs that moved a failed task on retire to fixedMrs: a second failure needs new ones."""
    def change(al):
        c = al['tasks'].get(task)
        if c and any(c.get('routedMrs') or []):
            c['fixedMrs'], c['routedMrs'] = _uniq(list(c.get('fixedMrs') or []) + c['routedMrs']), []
    jsonio.update_tracking(change)
    if (jsonio.read_state(paths.task_file(task)) or {}).get('failedQa'):
        jsonio.update_task_index(task, lambda x: x.pop('failedQa', None))


def failed_at(task, up=True):
    """When its newest failing QA result (its own; up, or failed since it was last promoted: or its parent's, a subtask fails with it) was tested; None = no result kept."""
    ix = jsonio.read_state(paths.task_file(task)) or {}
    up = up or bool(ix.get('failedQa'))
    par = jsonio.read_state(paths.task_file(str(ix['parent']))) or {} if up and ix.get('parent') else {}
    return max((at for r in [*(ix.get('envRuns') or []), *(par.get('envRuns') or [])] if r and int(r.get('fail') or 0) > 0
                and (at := util.parse_at(r.get('tested') or r.get('at')))), default=None)


_MERGED = {}   # (store file, its time) -> {<repo>!<iid>: merged_at} of the probes' merged MRs; the beat's own deploy plan adds to it


def known_merged(ref):
    """When an MR the deployed probes know as merged was merged (never changes, so no host call); None: not known."""
    from bossy.lib.deploys import canon_mr
    from pokey.lib.deployed import cached_rows
    f = osp.join(paths.kit_path('cache'), 'deployed-rows.json')
    key = (f, osp.getmtime(f) if osp.exists(f) else 0)
    if key not in _MERGED:
        _MERGED.clear()
        _MERGED[key] = {k[3:]: (v.get('mr') or {}).get('merged_at') for k, v in cached_rows(f).items() if k.startswith('mr|') and isinstance(v, dict)}
    return util.parse_at(_MERGED[key].get(canon_mr(util.mr_ref(ref))))


def _after(refs, since, opened=False, task=''):
    """One of these MRs merged after since (opened: or is open); an unread one proves nothing, a revert of this task is no fix."""
    for m in reversed(refs):
        if (known := known_merged(m)) and known <= since:
            continue
        repo, _, n = str(m).rpartition('!')
        try:
            r = host.invoke('mr.get', {'repo': proj_path(repo), 'n': n}) or {}
        except Exception:
            continue
        at = util.parse_at(r.get('merged_at'))
        if is_revert(r.get('title'), task):
            continue
        if opened and r.get('state') == 'opened' or at and at > since:
            return True
    return False


def taken_out(o, off=()):
    """The merged revert of this task with no MR of it merged in that repo since -> (it, True), ('', True) = none; (it, False): it could not be read, which holds too. off: ignored MRs."""
    off = {*off, *(str(x.get('mr')) for x in (o or {}).get('removed') or [] if isinstance(x, dict))}
    for ref in (o or {}).get('reverts') or []:
        if ref in off:
            continue
        repo, _, n = str(ref).rpartition('!')
        try:
            r = host.invoke('mr.get', {'repo': proj_path(repo), 'n': n}) or {}
        except Exception:
            r = {}
        at = util.parse_at(r.get('merged_at'))
        if not r:
            return ref, False
        if at and not _after([m for m in _linked(o) if str(m).rpartition('!')[0] == repo], at, task=o.get('task')):   # another repo's part does not bring it back
            return ref, True
    return '', True


def fix_mrs(task, o):
    """A failed task's fix MRs: the marked ones when one is open or merged after its newest failing QA result, else each linked one that is."""
    fx = [m for m in (o or {}).get('routedMrs') or [] if m]
    since = failed_at(task)
    return fx if not since or fx and _after(fx, since, True, task) else [m for m in _linked(o) if _after([m], since, True, task)]


def has_fix(task, o):
    """bool(fix_mrs): the newest MR is asked first and the first that counts ends it."""
    since = failed_at(task)
    return _after(_linked(o), since, True, task) if since else any((o or {}).get('routedMrs') or [])


def unfixed(task, o, failed=True):
    """Its newest QA result that failed has no MR of the task (tracked, else found by its tag) merged after it. failed=False: a task in any other status, see failed_at."""
    from crafty.lib.task_items import task_merged_mrs
    since = failed_at(task, up=failed)
    return bool(since) and not _after(_linked(o), since, task=task) and not _after(task_merged_mrs(task, o) or [], since, task=task)


def held_back(task, o, status, scope='', view=None):
    """The one rule of promote, the LIVE line and a direct write: a task short of promoted, whatever its status, is unfixed.
    A parent (view: its task, else read) follows its open subtasks instead, never from failed testing."""
    from crafty.lib.task_status import open_subtasks
    f = tracker.status_is(status, 'failedTesting', scope)
    if not status or tracker.status_is(status, ['promoted', 'inTest', 'closed'], scope) or not unfixed(task, o, failed=f):
        return False
    try:
        return f or not open_subtasks(tracker.get_task(task) if view is None else view)
    except Exception:   # not read: held, the next run asks again
        return True


def answered(parent, subs, back=''):
    """A failed parent's fix is there: an MR of it or of a subtask (tracked, else found by its tag) merged after its newest failing QA result and after back (set to failed since); neither time known: a marked fix MR."""
    from crafty.lib.task_items import task_merged_mrs
    ids, todo = [str(parent)], [str(s) for s in subs if s]
    while todo:   # a subtask's own subtasks too
        if (i := todo.pop(0)) not in ids:
            ids.append(i)
            todo += [str(s['id']) for s in (tracker.get_task(i) or {}).get('subtasks') or [] if s.get('id')]
    ts = jsonio.read_tracking()['tasks']
    os_ = [ts.get(i) or {} for i in ids]
    since = max((x for x in (failed_at(parent), util.parse_at(back)) if x), default=None)
    if not since:
        return any(any(o.get('routedMrs') or []) for o in os_)
    return _after(_uniq([m for o in os_ for m in [*(o.get('fixedMrs') or []), *_linked(o)]]), since) or any(_after(task_merged_mrs(i, o) or [], since, task=i) for i, o in zip(ids, os_))


def _linked(o):
    return _uniq([m for k in ('mrs', 'routedMrs') for m in (o or {}).get(k) or [] if m])


def no_fix(task, o):
    """The one text of a hold on unfixed / fix_mrs."""
    old = ', '.join(_linked(o))
    return f"failed testing, no fix MR marked that merged after it failed{f' ({old}: older, or not read)' if old else ''}: " \
           f"bossy.py track add -Task {task} -Mrs <newer fix MR>; none needed, on a person's word: crafty.py tracker status {task} promoted -Back '<why>'"


def run_track(action='show', **kw):
    """Run a track verb action with case-insensitive flags and explicit bound flag keys."""
    f = dict(_FLAGS)
    bound = {}
    for k, v in kw.items():
        n = k.replace('_', '').replace('-', '').lower()
        n = {'frm': 'from', 'items': 'item', 'mr': 'mrs'}.get(n, n)
        if n in f:
            if n in ('item', 'mrs', 'mergeafter') and not isinstance(v, (list, tuple)):
                v = [v] if v else []
            f[n] = ','.join(v) if n == 'onmerged' and isinstance(v, (list, tuple)) else v
            bound[next((x for x in ('OnMerged', 'HoldPromotion', 'MergeAfter') if x.lower() == n), cli.flag(n))] = v
    out = []
    try:
        _Track(f, bound, out).go(action)
    except _Fail as e:
        util.emit(out)   # the lines before the failure, as the ps1 streamed them
        raise cli.Stop(f'track: {e}', 1) from None
    return out


class _Track:
    def __init__(self, f, bound, out):
        self.f, self.bound, self.out = f, bound, out
        self.holds, self.gone, self.readd, self.memo, self.merged, self.judged = 0, {}, [], {}, False, None
        self.waves = paths.kit_path('waves')

    def say(self, *lines):
        self.out.extend(x for x in lines if x)

    def hold(self, s):
        """Record or emit a held-promotion message according to verbosity flags."""
        if self.f['quiet']:
            return
        if self.f['detail'] or self.f['task']:
            self.say(s)
        else:
            self.holds += 1

    # tracker + host reads
    def task_status(self, i, fresh=False):
        """Fetch the tracker status string for a task, pruning deleted tasks; fresh: skip the cross-beat cache (a view made in this beat is still used)."""
        try:
            return str((tracker.get_task(i, fresh=fresh) or {}).get('status') or '')
        except Exception as e:
            if jsonio.remove_gone_task(i, e):
                self.gone[i] = True
            return ''

    def unread(self, status):
        """The tracker was asked and gave no status (a failed read)."""
        return not status and config.conf().tracker_type != 'none'

    def judge(self, o):
        """MRs added by hand (o['unjudged']) are the fix of a task that failed testing, or of a done one in progress again (a launched fix round).
        False: its status was not read, the next run asks."""
        st = self.task_status(o['task'])
        if self.unread(st) and not self.gone.get(o['task']):
            return False
        self.judged = u = o.pop('unjudged')
        if tracker.status_is(st, ['failedTesting'] + (['inProgress'] if u.get('done') else [])):
            o['routedMrs'] = _uniq([*(o.get('routedMrs') or []), *u['mrs']])
        return True

    def route_fix(self, o, ref):
        """A tracked MR given again by hand is the fix a routed task waits for, unless the task failed (or its status was not read): it may be the one that failed."""
        t = o['task']
        if o.get('done') or not any(o.get('routes') or []) or ref in (o.get('routedMrs') or []):   # done: it waits for no fix, a mark would count after its next failure
            return False
        st = self.task_status(t)
        return not (self.unread(st) or tracker.status_is(st, 'failedTesting') or failed_at(t) or (jsonio.read_state(paths.task_file(t)) or {}).get('failedQa'))   # failedQa: in its fix round

    def mr_state(self, ref):
        if ref not in self.memo:
            self.memo[ref] = self._mr_state(ref)
        return self.memo[ref]

    def task_mr_state(self, o, ref):
        """A merged MR never changes: kept on the task record (o['mergedMrs']), so later beats skip its host call."""
        if ref in (o.get('mergedMrs') or []):
            return 'merged'
        s = self.mr_state(ref)
        if s == 'merged':
            o['mergedMrs'] = _uniq(list(o.get('mergedMrs') or []) + [ref])
            self.save(o, run=True)
        return s

    @staticmethod
    def _mr_state(ref):
        m = re.fullmatch(r'(?P<repo>[\w./-]+)!(?P<iid>\d+)', str(ref))
        if not m:
            return 'bad-ref'
        proj = proj_path(m['repo'])
        if not proj:
            return 'bad-ref (use <group/repo>!<iid>, or set "gitHostGroup" in kit.local.json)'
        h = host.invoke('mr.get', {'repo': proj, 'n': m['iid']})
        if not isinstance(h, dict) or not h:
            return 'unknown'
        if h.get('state') == 'opened' and h.get('head_pipeline'):
            ps = host.ci_state(str((h['head_pipeline'] or {}).get('status') or ''))
            if ps in ('failed', 'canceled'):
                return f'opened (pipeline {ps})'
        if h.get('state') == 'opened' and conflicts(h, proj):
            return 'opened (conflict)'
        return h.get('state')

    # tracking records
    def load(self, t):
        """Load the tracking record for a task, normalizing MR refs."""
        x = jsonio.read_state(paths.task_file(t)) or {}
        o = x.get('track') if isinstance(x.get('track'), dict) else jsonio.read_tracking()['tasks'].get(t)
        if o:
            o['mrs'] = _uniq(norm_ref(r) for r in o.get('mrs') or [])
        return o

    def save(self, o, run=False):
        """Persist updated task tracking state atomically to tracking.json."""
        def change(al):
            cur = al['tasks'].get(o['task'])
            if cur:
                new = [r for r in (norm_ref(x) for x in o.get('mrs') or []) if r and r not in (cur.get('mrs') or [])]
                if o.get('done') and not cur.get('done') and str(cur.get('reopenedAt') or '') != str(o.get('reopenedAt') or ''):
                    o['done'], o['reopenedAt'] = False, cur.get('reopenedAt')
                    for k in ROUND_FIELDS:
                        o.pop(k, None)
                elif cur.get('done') and not o.get('done') and str(cur.get('reopenedAt') or '') == str(o.get('reopenedAt') or '') and not new:
                    o['done'], o['doneAt'], o['openedAt'] = True, cur.get('doneAt'), cur.get('openedAt')
                if run:
                    for k in ('holdPromotion', 'onMerged', 'wave', 'planReleased', 'removed', 'routes'):
                        if k in cur:
                            o[k] = cur[k]
                        else:
                            o.pop(k, None)
                    off = [str(x.get('mr')) for x in cur.get('removed') or [] if isinstance(x, dict)]
                    rm = [r for r in _uniq(list(o.get('routedMrs') or []) + list(cur.get('routedMrs') or [])) if norm_ref(r) not in off]
                    for k in ('fixedMrs', 'mergedMrs'):
                        if o.get(k):
                            o[k] = [r for r in o[k] if norm_ref(r) not in off]
                    if rm:
                        o['routedMrs'] = rm
                    else:
                        o.pop('routedMrs', None)
                    if cur.get('unjudged') and cur['unjudged'] != self.judged:   # added while this run went on
                        o['unjudged'] = cur['unjudged']
                    elif not cur.get('unjudged'):   # removed while this run went on
                        o.pop('unjudged', None)
                for k in ('statedAfter', 'mergeHeads'):   # merge writes them (the brief's order and the reviewed head as of its last call)
                    if cur.get(k):
                        o[k] = cur[k]
                    else:
                        o.pop(k, None)
                for k in ('mrs', 'mergeAfter'):
                    o[k] = _uniq(list(o.get(k) or []) + list(cur.get(k) or []))
                if both := _uniq([*(o.get('reverts') or []), *(cur.get('reverts') or [])]):   # one noted while this run went on
                    o['reverts'] = both   # one taken off is in `removed`: taken_out passes over it
                if cur.get('inTestDue') and not o.get('inTestDue'):   # set by the promote's status hook mid-run
                    o['inTestDue'] = cur['inTestDue']
                if cur.get('discover'):
                    o['discover'] = True
            seen, rl = set(), []
            for x in list((cur or {}).get('removed') or []) + list(o.get('removed') or []):
                if isinstance(x, dict) and x.get('mr') and str(x['mr']) not in seen and str(x['mr']) not in self.readd:
                    seen.add(str(x['mr']))
                    rl.append(x)
            if rl:
                o['removed'] = rl
            else:
                o.pop('removed', None)
            o['mrs'] = _uniq(r for r in (norm_ref(x) for x in o.get('mrs') or []) if r not in seen)
            ma = []
            for x in o.get('mergeAfter') or []:
                p = str(x).split('>', 1)
                ma.append(f'{norm_ref(p[0])}>{norm_ref(p[1])}' if len(p) == 2 else x)
            o['mergeAfter'] = _uniq(ma)
            al['tasks'][o['task']] = o
        jsonio.update_tracking(change)

    def set_items(self, i):
        """Update the task Items checklist and MR links block via task_rollup."""
        from bossy.lib import task_rollup
        try:
            task_rollup.update_task_items(i, tracker.get_task(i), force=True)
        except Exception as e:
            log.write_log('calls', 'warn', {'what': f'Items of {i} not updated: {e}'})
        with contextlib.suppress(Exception):
            task_rollup.update_task_mr_links(i)

    # waves: runs still reviewing or fixing an MR
    def wave(self, run, refresh=False):
        """Read or refresh the wave report JSON for a workflow run."""
        wf = osp.join(self.waves, f'{run}.json')
        if refresh:
            from bossy.lib import report
            with contextlib.suppress(Exception), contextlib.redirect_stdout(io.StringIO()):
                report.wave_report(run)
        return jsonio.read_json(wf) if osp.exists(wf) else None

    @staticmethod
    def wave_dead(w):
        from bossy.lib import usage
        return usage.wave_dead(w)

    def wave_files(self, hours=0):
        cut = util.now().timestamp() - hours * 3600 if hours else 0   # 0: every wave
        return [osp.join(self.waves, n) for n in sorted(os.listdir(self.waves)) if n.endswith('.json') and osp.getmtime(osp.join(self.waves, n)) > cut] \
            if osp.isdir(self.waves) else []

    def in_flight(self, ref):
        """Return the active workflow step holding an MR ref, if any."""
        m = re.fullmatch(r'(?P<r>[\w./-]+)!(?P<i>\d+)', str(ref))
        if not m:
            return None
        pat = re.compile(rf"/{re.escape(m['r'].split('/')[-1])}/{host.MR_SEG_RX}/{m['i']}(\D|$)")
        for fp in self.wave_files(12):
            w = jsonio.read_json(fp) or {}
            if not w.get('running'):
                continue
            for name, ag in (w.get('agents') or {}).items():
                urls = [f"{x.get('url')}{x}" if isinstance(x, dict) else str(x) for x in (ag or {}).get('mrs') or []]
                if not any(pat.search(u) for u in urls):
                    continue
                lbl = next((x for x in w['running'] if re.fullmatch(rf'(build|review|fix|ship|ci):{re.escape(name)}', str(x))), None)
                if not lbl:
                    continue
                if self.wave_dead(w):
                    continue
                if osp.getmtime(fp) < util.now().timestamp() - 300:
                    w2 = self.wave(w.get('run'), refresh=True) or {}
                    if lbl not in (w2.get('running') or []):
                        continue
                return f"{lbl} ({w.get('run')})"
        return None

    def pending_ask(self, ref, recs=None, tracking=None):
        """The id of a pending decide record naming MR `ref` (<repo>!<n>, any group) or a task that tracks it; '' when none."""
        short = lambda r: re.sub(r'^.*/', '', str(r or '')).lower()
        tasks = {t.get('task') for t in ((tracking or jsonio.read_tracking()).get('tasks') or {}).values() if short(ref) in [short(x) for x in t.get('mrs') or []]}
        if recs is None:
            from _kit.decisions import records
            recs = records()
        return next((str(o.get('id')) for o in recs if o.get('status') == 'pending' and (short(ref) in [short(x) for x in o.get('mrs') or []]
                                                                                      or (o.get('task') and o.get('task') in tasks))), '')

    def producer_open(self, proj, iid):
        """Return True if an upstream producer MR in mergeAfter or statedAfter is not yet merged."""
        for x in jsonio.read_tracking()['tasks'].values():
            for pair, past in [*((y, ('merged',)) for y in x.get('mergeAfter') or []), *((y, ('merged', 'closed')) for y in x.get('statedAfter') or [])]:   # merge reads the brief again: a closed producer holds nothing
                p = str(pair).split('>', 1)
                if len(p) != 2:
                    continue
                m = re.fullmatch(r'(?P<r>[\w./-]+)!(?P<i>\d+)', norm_ref(p[0]))
                if m and m['i'] == str(iid) and (proj.lower() == m['r'].lower() or proj.lower().endswith('/' + m['r'].lower())) \
                        and self.mr_state(norm_ref(p[1])) not in past:
                    return True
        return False

    def route_refs(self, rt):
        """Return normalized MR refs belonging to a routed target run or task."""
        if str(rt.get('kind')) == 'run':
            w = self.wave(rt.get('to')) or {}
            rr = [x.get('url') if isinstance(x, dict) and x.get('url') else str(x) for ag in (w.get('agents') or {}).values() for x in (ag or {}).get('mrs') or []]
        else:
            rr = (self.load(str(rt.get('to'))) or {}).get('mrs') or []
        return _uniq(norm_ref(x) for x in rr)

    # holds
    def lag_live(self, o, fresh=True):
        """Return True if a lagged task is still in an active tracker status (fresh=False: an earlier beat's view will do)."""
        try:
            lv = str((tracker.get_task(o['task'], fresh=fresh) or {}).get('status') or '')
        except Exception:
            lv = ''
        if not lv or tracker.status_is(lv, ['inProgress', 'open', 'review']) or (tracker.status_is(lv, 'failedTesting') and (any(o.get('routedMrs') or []) or has_fix(o['task'], o))):
            return True
        o.pop('lagLine', None)
        self.save(o, run=True)
        return False

    def held_past(self, o):
        """Release a promotion hold when the task is already closed or in test."""
        if o.get('holdCheckedAt') and _mins(o['holdCheckedAt']) < util.fparam('track.holdCheckMinutes'):
            return ''
        hs = self.task_status(o['task'])
        if not hs or self.gone.get(o['task']):
            return ''
        o['holdCheckedAt'] = _stamp()
        past = tracker.status_is(hs, ['closed', 'inTest'])
        if past:
            o['done'], o['doneAt'], o['openedAt'] = True, o['holdCheckedAt'], opened_at(o.get('mrs') or [])
        self.save(o, run=True)
        if past:
            retire_fix(o['task'])
        return f"DONE {o['task']}: status '{hs}' already past promoted; hold dropped ({o.get('holdPromotion') or 'planned areas'})" if past else ''

    def done_of(self, fp):
        """A wave file's done entries ('<task> <item>' or '<task>', lower case, one space; {id} objects too), read once."""
        k = f'done:{fp}'
        if k not in self.memo:
            self.memo[k] = {' '.join(str(x.get('id') if isinstance(x, dict) else x).lower().split()) for av in ((jsonio.read_json(fp) or {}).get('agents') or {}).values()
                            if isinstance(av, dict) and isinstance(av.get('done'), list) for x in av['done']}
        return self.memo[k]

    @staticmethod
    def hold_keys(o, al):
        """A deferred-items hold -> {item: wave done entries that do it}: '<task> <item>' itself, '<other task>[: why]' its entry or task, a bare item '<task> <item>'."""
        m = re.fullmatch(r'deferred items:\s*(?P<l>.+)', str(o.get('holdPromotion') or '').strip())
        tk, out = str(o['task']).lower(), {}
        for x in _uniq(' '.join(x.lower().split()) for x in re.split(r',(?![^()]*\))', m['l']) if x.strip()) if m else []:
            t = re.split(r'[\s:]', x, maxsplit=1)[0]
            out[x] = {x} if t == tk else {x, t} if t in al else {f'{tk} {x}'}
        return out

    def hold_skip(self, o):
        """Wave files that already list a held item done when the hold is set: an older round's (a report refresh rewrites them later), never a release."""
        keys = set().union(*self.hold_keys(o, self.tracked_lower()).values())
        return sorted(osp.basename(fp) for fp in self.wave_files() if self.done_of(fp) & keys)

    @staticmethod
    def tracked_lower():
        return {str(k).lower(): v for k, v in jsonio.read_tracking()['tasks'].items()}

    def clear_stale_hold(self, o, al=None):
        """Drop a deferred-items hold once each item is done: its task tracked done, or a wave not in holdSkip lists it done. al: tracked_lower() of a caller with many holds."""
        hp = str(o.get('holdPromotion') or '')
        al = self.tracked_lower() if al is None else al
        keys = self.hold_keys(o, al)
        if not keys:
            return ''
        skip = o.get('holdSkip')
        wd = set().union(*(self.done_of(fp) for fp in self.wave_files() if osp.basename(fp) not in skip)) if isinstance(skip, list) else set()   # no snapshot: tracked-done only

        def done(x):
            t = re.split(r'[\s:]', x, maxsplit=1)[0]
            return bool(keys[x] & wd) or t != str(o['task']).lower() and bool((al.get(t) or {}).get('done'))
        if not all(done(x) for x in keys):
            return ''

        def change(t):
            if t['tasks'].get(o['task']):
                t['tasks'][o['task']].pop('holdPromotion', None)
                t['tasks'][o['task']].pop('holdSkip', None)
        jsonio.update_tracking(change)
        o.pop('holdPromotion', None)
        o.pop('holdSkip', None)
        items = keys
        return f"RELEASED {o['task']}: hold '{hp}' dropped: its {len(items)} item(s) done (tracked task or a wave's done list)"

    # verbs
    def go(self, action):
        """Dispatch the requested track subcommand action."""
        f = self.f
        if f['rebuild']:
            action = 'rebuild'
        if action == 'status':
            action = 'show'
        if action == 'ignore':
            mrs = config.split_list(f['mrs'])
            self.say(*(host.mr_ignore(mrs, f['reason']) or []))
            tasks = jsonio.read_tracking()['tasks']
            for r in (norm_ref(x) for x in mrs):
                for t in tasks.values():
                    if r in [norm_ref(x) for x in t.get('mrs') or []]:
                        self.say(f"NOTE {r} is an MR of task {t['task']}: ignore only hides it from the untracked-MR watch; to drop it from the task: "
                                 f"bossy.py track remove -Task {t['task']} -Mrs {r}")
            return
        if action == 'show':
            rows = jsonio.read_tracking()['tasks']
            ids = [util.norm_task(f['task'])] if f['task'] else [o['task'] for o in rows.values() if not o.get('done')]
            for i in ids:
                o = rows.get(i)
                if not o:
                    raise _Fail(f"show: {f['task']} untracked")
                self.say(f"{i} : {', '.join(o.get('mrs') or [])} | {'done' if o.get('done') else 'open'}"
                         + (f" | HELD: {o['holdPromotion']}" if o.get('holdPromotion') else ''))
            return
        getattr(self, 'do_' + action.replace('-', '_'))()

    def do_rebuild(self):
        rebuild(self)

    def do_rollup(self):
        f = self.f
        from bossy.lib import task_rollup
        self.say(*_lines(task_rollup.task_rollup(f['task'], f['from'], f['quiet'], f['status'], f['all'], f['apply'])))

    def do_forget_item(self):
        from bossy.lib import task_rollup
        self.say(*_lines(task_rollup.forget_items(self.f['task'], self.f['item'])))

    def do_links(self):
        from bossy.lib import task_rollup
        self.say(*_lines(task_rollup.task_mr_links(util.norm_task(self.f['task']), self.f['since'] or '7d', self.f['apply'])))

    def do_markers(self):
        from bossy.lib import task_rollup
        self.say(*_lines(task_rollup.task_markers(util.norm_task(self.f['task']), self.f['apply'])))

    def do_add(self):
        """Register or update tracked MRs, merge dependencies, and holds for a task."""
        f, b = self.f, self.bound
        given, task = f['task'], util.norm_task(f['task'])
        refs = _uniq(norm_ref(x) for x in re.split(r'\s*,\s*', ','.join(f['mrs'] or [])))
        if [r for r in refs if r and not MR_REF.fullmatch(r)]:
            raise _Fail(f"track add: {', '.join(r for r in refs if r and not MR_REF.fullmatch(r))} is no MR ref: give <repo>!<iid> (an MR URL with the project path works too)")
        refs = [r for r in refs if r]
        titled = _uniq(task_of_mr(r) for r in refs)
        from bossy.lib import outcomes
        if task:
            if titled and task not in titled:
                self.say(f"NOTE: the MR title names {', '.join(titled)}; registering under -Task {task}")
        elif len(titled) == 1:
            task = titled[0]
            self.say(f'NOTE: registering under {task} (MR title)')
        elif titled:
            self.say(*_lines(outcomes.track_add_per_task(refs, b)))
            return
        if not task and not given and f['discover'] and refs and all(mr_named(r) for r in refs):   # an item with no tracker task on purpose
            self.say(f"NO-TASK {', '.join(refs)}: the MR title names no tracker task: nothing tracked (a task made later: bossy.py track add -Task <id> -Mrs ...)")
            return
        if not task:
            raise _Fail(f"add needs a real -Task id (got '{given}'; the tracker id without its tag, as in the MR title)")
        from crafty.lib import task_items
        try:
            task = task_items.resolve_tracker_id(task)
        except NotImplementedError:
            raise
        except Exception as e:
            raise _Fail(f'add: {e}') from None
        if f['mergeafter']:   # a gone task's record is dropped by the next run, its merge order with it
            try:
                tracker.get_task(task)
            except Exception as e:   # another read error passes
                if tracker.task_gone(e):
                    raise _Fail(f'add: {task} is no tracker task: the merge order would be dropped; give its real id') from None
        on_merged = re.split(r'\s*,\s*', str(f['onmerged'] or 'promoted'))
        o = self.load(task) or {'task': task, 'mrs': [], 'onMerged': on_merged, 'done': False, 'created': _stamp()}
        refs, und = self.no_reverts(task, refs)
        before = len(o['mrs'])
        self.readd = [*refs, *und]
        if f['discover'] and config.conf().tracker_repos:
            got = find_task_mrs(task, undone=und)
            refs = _uniq(refs + (got or []))
            if got is not None:
                o['discoveredAt'] = _stamp()
        if und:
            o['reverts'] = _uniq([*(o.get('reverts') or []), *und])
        prior = list(o['mrs'])
        o['mrs'] = _uniq(list(o['mrs']) + refs)
        given = [r for r in self.readd if r and r not in und and (r not in prior or self.route_fix(o, r))]   # a re-added MR (the one that failed) is no fix
        if not o.get('done') and any(o.get('routes') or []) and (again := [r for r in _uniq(self.readd) if r in prior and r not in [*given, *und, *(o.get('routedMrs') or [])]]):
            self.say(f"NOTE: {', '.join(again)} was on {task} already, and {task} failed testing or its status was not read: not taken as its fix. It is the fix: "
                     f"bossy.py track remove -Task {task} -Mrs {','.join(again)}, then the same track add")
        if given and any(o.get('routes') or []):
            o['routedMrs'] = _uniq(list(o.get('routedMrs') or []) + given)   # its fix MRs: they promote it, deploy intest moves it
        elif given:
            u = o.get('unjudged') or {}
            o['unjudged'] = {'mrs': _uniq([*(u.get('mrs') or []), *given]), 'done': bool(o.get('done') or u.get('done'))}
            self.judge(o)
        if 'OnMerged' in b:
            o['onMerged'] = on_merged
        if f['discover']:
            o['discover'] = True
        if f['wave']:
            o['wave'] = f['wave']
        if 'HoldPromotion' in b:
            if f['holdpromotion']:
                o['holdPromotion'] = f['holdpromotion']
                o['holdSkip'] = self.hold_skip(o)
            else:
                o.pop('holdPromotion', None)
                o.pop('holdSkip', None)
                o['planReleased'] = _stamp()
        ma = [x for x in re.split(r'\s*,\s*', ','.join(f['mergeafter'] or [])) if x]
        if ma:
            o['mergeAfter'] = _uniq(list(o.get('mergeAfter') or []) + ma)
            for pair in ma:   # it would merge before its producer
                p = pair.split('>', 1)
                m = re.fullmatch(r'(?P<repo>[\w./-]+)!(?P<iid>\d+)', norm_ref(p[0])) if len(p) == 2 else None
                pp = proj_path(m['repo']) if m else None
                if not m or not pp or self.mr_state(norm_ref(p[1])) == 'merged':
                    continue
                h, ends = host.invoke('mr.get', {'repo': pp, 'n': m['iid']}, no_memo=True), f'it merges after {norm_ref(p[1])}'
                if not isinstance(h, dict) or not h:
                    self.say(f'NOTE: {norm_ref(p[0])}: could not check for a scheduled merge ({ends}): cancel one on the MR now')
                elif h.get('merge_when_pipeline_succeeds'):
                    host.invoke('mr.unauto', {'repo': pp, 'n': m['iid']})
                    self.say(f'NOTE: {norm_ref(p[0])}: its scheduled merge could NOT be cancelled ({ends}): cancel it on the MR now' if host.LAST_FAILED else
                             f'NOTE: cancelled the scheduled merge of {norm_ref(p[0])}: {ends}')
        if o.get('done') and len(o['mrs']) > before:
            o['done'], o['reopenedAt'] = False, _stamp()
            for k in ROUND_FIELDS:
                o.pop(k, None)
        elif not o.get('done'):
            o['done'] = False
        self.save(o)
        s = self.load(task) or o
        self.set_items(task)
        self.say(f"tracking {task} : {', '.join(s.get('mrs') or [])}" + (f" | fix MRs: {', '.join(s['routedMrs'])}" if any(s.get('routedMrs') or []) else '') + (' | merge-after: ' + ', '.join(s['mergeAfter']) if s.get('mergeAfter') else '')
                 + f" -> on all merged: {' -> '.join(s.get('onMerged') or [])}" + (f" (promotion HELD: {s['holdPromotion']})" if s.get('holdPromotion') else '')
                 + (' (no MR found yet: every run looks again)' if f['discover'] and not s.get('mrs') else ''))
        if s.get('done'):   # the run skips a done record: its real outcome, never the plan above
            self.say(f"KEPT {task}: {s['kept']}" if s.get('kept') else f"DONE {task}: all MRs merged earlier; status '{self.task_status(task)}'")
        elif s.get('mrs') and all(self.mr_state(r) == 'merged' for r in s['mrs']):
            self.out.extend(run_track('run', task=task, detail=f['detail'], quiet=f['quiet']))
        if refs:
            with contextlib.suppress(NotImplementedError):
                self.say(*_lines(outcomes.add_area_subtask_track(task, f['area'], refs, b)))

    def no_reverts(self, task, refs):
        """These MRs without the ones that take a change of this task out -> (its MRs, the reverts): a revert is no fix and promotes nothing."""
        title = lambda repo, n: ((host.invoke('mr.get', {'repo': p, 'n': n}) if (p := proj_path(repo)) else None) or {}).get('title')
        und = [r for r in refs if MR_REF.fullmatch(str(r)) and is_revert(title(*str(r).rsplit('!', 1)), task)]
        for r in und:
            self.say(f'NOTE: {r} takes a change of {task} out: kept as its revert, not as a fix')
        return [r for r in refs if r not in und], und

    def do_remove(self):
        """Remove tracked MR refs from a task or drop its tracking entry."""
        f = self.f
        task = util.norm_task(f['task'])
        refs = _uniq(norm_ref(x) for x in config.split_list(f['mrs']))
        if not refs and ''.join(f['mrs'] or []).strip():
            raise _Fail(f"remove: no MR ref in -Mrs '{','.join(f['mrs'])}' (<repo>!<iid>)")
        from bossy.lib import task_rollup
        if not task or not refs:
            self.say(*_lines(task_rollup.track_drop(task, self.load(task) if task else None, f['reason'], f['force'])))
            return
        o = self.load(task)
        if not o:
            raise _Fail(f'remove: {task} is not tracked')
        miss = [r for r in refs if r not in o['mrs'] and r not in (o.get('reverts') or [])]
        if miss:
            raise _Fail(f"remove: {', '.join(miss)} not on {task} (its MRs: {', '.join(o['mrs'])})")
        at = _stamp()

        def change(al):
            c = al['tasks'][task]
            c['mrs'] = [r for r in (norm_ref(x) for x in c.get('mrs') or []) if r and r not in refs]
            for k in ('mergeAfter', 'statedAfter'):
                c[k] = [x for x in c.get(k) or [] if not any(norm_ref(y) in refs for y in str(x).split('>', 1))]
            late = c.get('unjudged') or {}
            for d, k in ((c, 'routedMrs'), (c, 'fixedMrs'), (c, 'mergedMrs'), (c, 'reverts'), (late, 'mrs')):   # a wrong MR is no fix
                if d.get(k):
                    d[k] = [r for r in d[k] if norm_ref(r) not in refs]
            if late and not late.get('mrs'):
                c.pop('unjudged')
            c['removed'] = [x for x in c.get('removed') or [] if x and str(x.get('mr')) not in refs] + [{'mr': r, 'at': at, 'reason': f['reason']} for r in refs]
            for k in ('allMergedAt', 'mergedSeenAt', 'lagLine', 'lagAt'):
                c.pop(k, None)
        jsonio.update_tracking(change)
        self.set_items(task)
        s = self.load(task) or {}
        self.say(f"removed {', '.join(refs)} from {task}" + (f" ({f['reason']})" if f['reason'] else '')
                 + f": its MRs now {', '.join(s.get('mrs') or []) or 'none'}; listed under removed (track add -Mrs re-attaches)")

    def do_route(self):
        """Route a failed or bug task onto a target run or task and re-evaluate."""
        f = self.f
        frm, to = util.norm_task(f['from']), str(f['to'] or '').strip()
        if not frm or not to:
            raise cli.Stop('usage: bossy.py track route -From <failed or [Bug] task> -To <task id | run id> [-Items <check ids>] [-Mrs <its fix MRs already open or merged>]')
        kind = 'run' if run_known(self.waves, to) else 'task'
        if kind == 'task':
            to = util.norm_task(to)
            if not to or to == frm:
                raise _Fail(f"route: -To {f['to']} is neither a run (no waves/{f['to']}.json or launch record) nor another task id")
            if not route_target_live(self.waves, {'to': to, 'kind': kind}):   # an ended run's name stored as a task held its source forever
                raise _Fail(f"route: -To {to}: no run (waves/{to}.json) and no tracker task by that id: nothing routed (a live run or task id)")
        given = _uniq(norm_ref(x) for x in config.split_list(f['mrs']))
        given, und = self.no_reverts(frm, given)
        o = self.load(frm) or {'task': frm, 'mrs': [], 'onMerged': ['promoted'], 'done': False, 'created': _stamp()}
        if und:
            o['reverts'] = _uniq([*(o.get('reverts') or []), *und])
        if o.get('done'):
            o['routes'], o['routedMrs'] = [], []
        at = _stamp()
        rt = {'to': to, 'kind': kind, 'items': config.split_list(f['item']), 'at': at}
        if kind == 'run':
            self.wave(to, refresh=True)
        st = {r: self.mr_state(r) for r in self.route_refs(rt) if r not in given}
        unk = [r for r, v in st.items() if v == 'unknown' or str(v).startswith('bad-ref')]
        if unk:
            raise _Fail(f"route: MR state of {', '.join(unk)} not read (host auth / gitHostGroup): nothing routed")
        rt['base'] = [r for r, v in st.items() if v == 'merged']
        o['routes'] = [x for x in o.get('routes') or [] if x and str(x.get('to')) != to] + [rt]
        if given:
            o['mrs'] = _uniq(list(o.get('mrs') or []) + given)
            o['routedMrs'] = _uniq(list(o.get('routedMrs') or []) + given)
            self.readd = [*given, *und]
        if kind == 'run':
            o['wave'] = to
        o['done'] = False
        for k in ROUND_FIELDS:
            o.pop(k, None)
        o['reopenedAt'] = at
        self.save(o)
        if tracker.status_is(self.task_status(frm), 'failedTesting'):   # a person may move it on in the tracker: it failed still (route_fix)
            jsonio.update_task_index(frm, lambda x: x.update(failedQa=True))
        qa = [i for i in rt['items'] if re.fullmatch(r'QA\d+', str(i))]
        if qa:   # its QA findings Items are fixed there: supervise stops asking (same field as bugbrief)
            jsonio.update_task_index(frm, lambda x: x.update(qaBriefed=list(dict.fromkeys(list(x.get('qaBriefed') or []) + qa))))
        self.say(f'routed {frm} -> {kind} {to}' + (f" (checks {', '.join(rt['items'])})" if rt['items'] else '')
                 + f": its new MRs join {frm}; all merged -> {frm} {' -> '.join(o.get('onMerged') or [])}"
                 + (f" (already merged there, not counted: {', '.join(rt['base'])})" if rt['base'] else ''))
        self.out.extend(run_track('run', task=frm, detail=True, quiet=f['quiet']))

    def do_run(self):
        """Evaluate all open tracked tasks, re-arm automerges, and promote ready items."""
        f, quiet = self.f, self.f['quiet']
        ig = [norm_ref(x) for x in ((jsonio.read_state(paths.kit_path('mr-ignore')) or {}).get('mrs') or {})]
        if not f['task']:
            self.rearm()
            sl = self.share_area_mrs()
            if not quiet:
                self.say(*sl)
            al = self.tracked_lower()   # read once: one read per held task was 21 s of each run
            for sh in [t for t in al.values() if t.get('done') and t.get('holdPromotion')]:
                rl = self.clear_stale_hold(sh, al)
                if rl and not quiet:
                    self.say(rl)
        ft = util.norm_task(f['task']) if f['task'] else ''
        todo_ids = sorted((t for t in jsonio.read_tracking()['tasks'].values() if not t.get('done') and (not f['task'] or t.get('task') in (f['task'], ft))),
                          key=lambda t: str(t.get('checkedAt') or ''))
        for i in [t['task'] for t in todo_ids]:
            self.run_one(i, ig)
        self.released_taken_out(ig, (f['task'], ft) if f['task'] else ())
        if self.holds:
            self.say(f'HOLD: {self.holds} task(s) waiting for their review/fix round (-Detail lists them)')
        if self.merged:
            os_.start_detached(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), 'cleanup', '-WorktreesOnly',
                                                   '-WorktreeIdleHours', str(util.param('cleanup.worktreeIdleHours', 2)), '-Quiet'])
        from bossy.lib import hooks
        if f['stream']:   # the rollup can outlast the caller's time limit: what was promoted is said before it
            util.emit(self.out)
            sys.stdout.flush()
            self.out.clear()
        try:
            self.say(*_lines(hooks.run('track_rollup', quiet=quiet, only={*(t['task'] for t in todo_ids), ft} if f['task'] else None)))
        except Exception as e:
            self.say(f"ROLLUP hook failed: {str(e).splitlines()[0] if str(e) else e}")

    def share_area_mrs(self, hours=48):
        """An area MR carrying items of several tasks: every tracked task its launch row names tracks it, not only its branch's task."""
        from bossy.lib import outcomes
        runs = {osp.basename(str(x['wfDir']).rstrip('\\/')): str(x['run']) for x in util.read_json_files(paths.kit_path('launches'), 'self-*.json') if x.get('wfDir') and x.get('run')}
        rows, al, out = outcomes.item_task_map(), jsonio.read_tracking()['tasks'], []
        for fp in self.wave_files(hours):
            w = jsonio.read_json(fp) or {}
            run = runs.get(str(w.get('run') or ''), '')
            for aid, ag in ((w.get('agents') or {}).items() if run else ()):
                refs = [r for r in _uniq(norm_ref(x.get('url') if isinstance(x, dict) and x.get('url') else str(x)) for x in (ag or {}).get('mrs') or []) if MR_REF.fullmatch(r)]
                for t in _uniq(t for r in rows if r['run'] == run and r['agent'] == aid for t in r['tasks']):
                    rec = al.get(t)
                    off = [str(x.get('mr')) for x in (rec or {}).get('removed') or [] if isinstance(x, dict)]
                    new = [r for r in refs if rec and r not in [norm_ref(m) for m in rec.get('mrs') or []] and r not in off]
                    if not new or rec.get('done') and not tracker.status_is(self.task_status(t), ['failedTesting', 'inProgress', 'open', 'review']):   # a done task reopens only for a fix round
                        continue
                    try:
                        out += [f"SHARED {', '.join(new)} -> {t}: its area ({run} {aid}) carries {t}'s items"] + _lines(run_track('add', task=t, mrs=new, quiet=True))
                    except cli.Stop as e:
                        out.append(f'WARNING SHARED {t}: {e}')
        return out

    def rearm(self):
        """A later push cancels merge-when-green: re-armed unless held, conflicting, red or waiting for its producer; only for the head it was
        set for or a rebase with the same diff, any other head was not reviewed (repos[].ci.fullTests: nor fully tested, a rebase too)."""
        am = jsonio.read_tracking().get('automerge') or {}
        if not am:
            return
        keep = {}
        from crafty.lib import process_gates
        from crafty.lib.pipes import full_asked, mr_ci_off, required_open
        for ref in list(am):
            m = re.fullmatch(r'(?P<proj>.+)!(?P<iid>\d+)', ref)
            if not m:
                continue
            h = host.invoke('mr.get', {'repo': m['proj'], 'n': m['iid']}, no_memo=True)   # an older head or target is no proof
            if not isinstance(h, dict) or not h:
                keep[ref] = am[ref]
                continue
            if h.get('state') != 'opened':
                continue
            keep[ref] = am[ref]
            sha, was = str(h.get('sha') or ''), am[ref] if isinstance(am[ref], dict) else {}
            if was.get('cancel') and not process_gates.mark_stands(was['cancel'], m['proj'], m['iid'], str(h.get('source_branch') or '')):
                was = keep[ref] = {k: v for k, v in was.items() if k != 'cancel'}
                jsonio.update_tracking(lambda t, ref=ref, was=was: t.setdefault('automerge', {}).update({ref: was}))
            if why := was.get('cancel') or process_gates.standing_no(m['proj'], m['iid'], str(h.get('source_branch') or '')):   # the owner's no, or his yes taken back
                if why.startswith('unreadable decision record'):   # nobody said no: held, never cancelled for good
                    self.say(f'HOLD {ref}: {why}')
                    continue
                left = process_gates.take_back(ref, why)
                keep.pop(ref)   # take_back keeps what the host did not cancel
                self.say(f"{'NEEDS CANCEL' if 'NOT confirmed' in left else 'HOLD'} {ref}: {why}; {left}")
                continue
            same = bool(sha) and (sha == was.get('sha') or not full_asked(m['proj']) and bool(was.get('diff')) and was['diff'] == host.diff_key(host.invoke('mr.changes', {'repo': m['proj'], 'n': m['iid']}, no_memo=True), sha))
            if sha and h.get('merge_when_pipeline_succeeds') and not (same and was.get('target') == h.get('target_branch')):   # GitHub and Azure keep it armed after a push
                host.invoke('mr.unauto', {'repo': m['proj'], 'n': m['iid']})
                self.say(f"NEEDS REVIEW {ref}: head {sha[:8]} into {h.get('target_branch')} is not what was set to merge ({str(was.get('sha') or 'not recorded')[:8]} into {was.get('target') or 'not recorded'}): "
                         + ('its scheduled merge could NOT be cancelled, cancel it on the MR now' if host.LAST_FAILED else 'its scheduled merge was cancelled') + '; review it, then devtools.py merge')
                continue
            if process_gates.merge_held(m['proj']):
                continue
            hp = host.ci_state(str((h.get('head_pipeline') or {}).get('status') or '')) if h.get('head_pipeline') else ''
            none = not h.get('head_pipeline') and not mr_ci_off(m['proj'])   # a repo without MR pipelines never gets one: its own line below names the command
            if not h.get('merge_when_pipeline_succeeds') and (hp == 'unknown' or none):   # a wait nobody can judge is said
                self.say(f'HOLD {ref}: ' + (f"its checks could not be read ({str(h['head_pipeline'].get('why') or '')[:200]})" if hp == 'unknown' else 'no check result on its head yet') + ': not merged')
            if h.get('merge_when_pipeline_succeeds') or h.get('draft') or hp in ('failed', 'canceled', 'unknown') or none:
                continue
            if conflicts(h, m['proj']):
                self.say(f"HOLD {ref}: it is in conflict with {h.get('target_branch')}: rebase it; not merged")
                continue
            if self.producer_open(m['proj'], m['iid']) or self.in_flight(f"{m['proj'].split('/')[-1]}!{m['iid']}"):
                continue
            if ask := self.pending_ask(ref):   # an open owner question on this MR or its task (lesson 2026-12-05)
                self.say(f'HOLD {ref}: decision {ask} is pending: no re-arm until it is answered')
                continue
            if was.get('target') != h.get('target_branch'):
                self.say(f"NEEDS REVIEW {ref}: its target is now {h.get('target_branch')}, set to merge into {was.get('target') or 'not recorded'}: no re-arm; review it, then devtools.py merge")
                continue
            if not same:
                self.say(f'NEEDS REVIEW {ref}: head {sha[:8] or "?"} is not the one set to merge ({str(was.get("sha") or "not recorded")[:8]}): no re-arm; review it, then devtools.py merge')
                continue
            if mr_ci_off(m['proj']):   # no pipeline judges it: only devtools.py merge reads the head's local proof
                self.say(f"HOLD {ref}: no MR CI in this repo (ci.mrPipelines false): run devtools.py merge for head {sha[:8]}")
                continue
            if gaps := required_open(m['proj'], {**h, 'iid': m['iid']}):
                self.say(f"HOLD {ref}: required CI job {', '.join(g['job'] + ' ' + g['status'] for g in gaps)}: no re-arm until it is green")
                continue
            try:
                r = host.invoke('mr.merge', {'repo': m['proj'], 'n': m['iid'], 'sha': sha, 'auto': hp != 'success'}) or {}
            except stops.Stopped as e:   # this MR waits; the tasks after it do not
                self.say(f'HOLD {ref}: {e}')
                continue
            if not r and host.LAST_FAILED and host.NO_AUTO in host.LAST_ERROR:
                self.say(f'HOLD {ref}: {host.LAST_ERROR}')
                continue
            if r.get('auto_merge') == 'kit':   # no merge-when-green on the host: this list waits for green
                if r.get('auto_why'):
                    self.say(f"HOLD {ref}: {r['auto_why']}: not merged")
                continue
            if hp == 'success' and not r.get('merge_when_pipeline_succeeds'):   # the kit's own wait ended: merged, or the host's reason
                self.say(f'merged {ref}: its checks are green' if r.get('state') == 'merged' else
                         f"HOLD {ref}: its checks are green, the host did not merge it ({(host.LAST_ERROR if host.LAST_FAILED else '')[:200] or 'no reason given'})")
                continue
            st = 'merged' if r.get('state') == 'merged' else 'scheduled' if r.get('merge_when_pipeline_succeeds') else 'FAILED - check the MR'
            self.say(f're-armed merge-when-green for {ref} (it was dropped, probably by a push after scheduling): {st}')
        now = jsonio.read_tracking().get('automerge') or {}
        gone = [r for r in am if r not in keep and not (isinstance(now.get(r), dict) and now[r].get('cancel'))]
        if gone:
            def change(t):
                for r in gone:
                    (t.get('automerge') or {}).pop(r, None)
            jsonio.update_tracking(change)

    def planned(self, o):
        """Return planned areas still awaiting delivery for a task."""
        from bossy.lib import outcomes
        return list(outcomes.planned_areas(o['task'], o.get('planReleased'), merged=True) or [])

    def closed_dropped(self, o, ig):
        """ig + the task's closed (never merged) MRs whose repo has another of its MRs open or merged: a closed duplicate never blocks
        'all merged'; a closed MR alone in its repo still does (ATTENTION)."""
        st = {r: self.task_mr_state(o, r) for r in o['mrs']}
        live = {str(r).split('!')[0] for r, v in st.items() if v != 'closed'}
        cl = [r for r, v in st.items() if v == 'closed' and str(r).split('!')[0] in live]
        return _uniq(list(ig) + cl) if cl else ig

    def merge_dep(self, o, dep, wt):
        """Merge an MR whose producer merged, only at the reviewed head its waiting merge call named."""
        last = lambda r: (norm_ref(r) or str(r)).lower().rsplit('/', 1)[-1]
        pin = next((h for r, h in (o.get('mergeHeads') or {}).items() if last(r) == last(dep)), '')
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'devtools.py'), 'merge', wt, dep.rsplit('!', 1)[-1], *(['--head', pin] if pin else [])], timeout=900)   # param-ok: hang bound
        return '\n'.join(x for x in ('' if pin else 'no reviewed head recorded, merged as it is now', r.out, r.err) if x)

    def released_taken_out(self, ig, only=()):
        """A released task's change taken out by a merged Revert MR: said each run, its record stays done."""
        for o in jsonio.read_tracking()['tasks'].values():
            tk = o.get('task')
            if not o.get('done') or only and tk not in only:
                continue
            und = []
            back = find_task_mrs(tk, recent=True, partial=True, undone=und) or []   # the repos' shared newest lists: no search per task
            if new := [r for r in und if r not in (o.get('reverts') or [])]:
                o['reverts'] = [*(o.get('reverts') or []), *new]
                self.save(o, run=True)
            if o.get('reverts') and (rv := taken_out({**o, 'mrs': _uniq([*(o.get('mrs') or []), *back])}, ig))[0] and rv[1] and not tracker.status_is(self.task_status(tk), 'closed'):
                self.say(f"HOLD {tk}: released, and its change was taken out by {rv[0]}: bring it back with a new MR (bossy.py track add "
                         f"-Task {tk} -Mrs <it>); no revert of this task: bossy.py track remove -Task {tk} -Mrs {rv[0]}")

    def run_one(self, i, ig):
        """Evaluate MR states, holds, and routes for a single tracked task."""
        quiet = self.f['quiet']
        o = self.load(i)
        if not o or o.get('done'):
            return
        real = util.norm_task(i)
        if real != i:   # an MR ref or title as task id: moved
            if not real:
                real = next((t for t in (task_of_mr(r) for r in o['mrs']) if t), '')

            def change(t):
                if real:
                    n = t['tasks'].get(real) or dict(o)
                    n['task'] = real
                    for k in ('mrs', 'mergeAfter'):
                        n[k] = _uniq(list(n.get(k) or []) + list(o.get(k) or []))
                    t['tasks'][real] = n
                t['tasks'].pop(i, None)
            jsonio.update_tracking(change)
            self.say(f'MOVED {i}: no tracker id; its MRs track under {real}' if real else
                     f"ATTENTION {i}: no tracker id, dropped: register its MRs: bossy.py track add -Task <id> -Mrs {','.join(o['mrs'])}")
            return
        o['checkedAt'] = _stamp()
        self.save(o, run=True)
        o['mrs'] = _uniq(norm_ref(r) for r in o.get('mrs') or [])
        tk = o['task']
        if o.get('unjudged') and self.judge(o):
            self.save(o, run=True)
        plan_held = bool(o['mrs']) and bool(self.planned(o))
        lag_min = util.fparam('track.lagRecheckMinutes', 30)
        if o.get('lagLine') and not o.get('holdPromotion') and not plan_held and o.get('lagAt') and _mins(o['lagAt']) < lag_min and not quiet and self.lag_live(o, fresh=False):   # a repeat of a line <= lagRecheckMinutes old: no fresh view per beat (API-1)
            self.say(o['lagLine'])
        if o['mrs'] and (not o.get('lagAt') or _mins(o['lagAt']) >= lag_min):
            o['lagAt'] = _stamp()
            o.pop('lagLine', None)
            self.save(o, run=True)
            ig = self.closed_dropped(o, ig)
            ms = [self.task_mr_state(o, r) for r in o['mrs'] if not (self.task_mr_state(o, r) == 'closed' and r in ig)]
            ls = self.task_status(tk)
            fx = fix_mrs(tk, o) if tracker.status_is(ls, ['failedTesting', 'inProgress']) else []   # a fix round follows its fix MRs only
            if fx and any(str(self.mr_state(r)).startswith('opened') for r in fx) or ls and any(str(x).startswith('opened') for x in ms) and tracker.status_is(ls, 'open'):
                try:
                    rv = str(tracker.set_status(tk, 'review', f"failed testing, fix MR open: {', '.join(fx)}" if fx else '') or '')
                    lr = f'KEPT {tk}: {rv[9:]}' if rv.startswith('SKIPPED') else f"DONE {tk}: status '{ls}' -> review (its MR is open)"
                except Exception as e:
                    lr = f"ATTENTION {tk}: could not set status 'review' (status '{ls}' lags its open MR): {e}"
                if not quiet:
                    self.say(lr)
            elif ls and all(x == 'merged' for x in ms) and (fx or tracker.status_is(ls, ['inProgress', 'open', 'review'])):
                if not o.get('mergedSeenAt'):
                    o['mergedSeenAt'] = _stamp()
                    self.save(o, run=True)
                elif not o.get('holdPromotion') and not plan_held and _mins(o['mergedSeenAt']) >= util.fparam('track.lagMinutes', 60) and self.lag_live(o):
                    o['lagLine'] = f"LAG {tk}: all MRs merged at {util.hhmm(o['mergedSeenAt'])}, status still '{ls}'"
                    self.save(o, run=True)
                    if not quiet:
                        self.say(o['lagLine'])
        for pair in _uniq([*(o.get('mergeAfter') or []), *(o.get('statedAfter') or [])]):
            m = re.fullmatch(r'(?P<dep>[^>]+)>(?P<on>.+)', str(pair))
            if not m:
                continue
            dep, on = m['dep'].strip(), m['on'].strip()
            owner = self.in_flight(dep)
            if owner:
                self.hold(f'HOLD {tk}: {dep} waits for its review ({owner} still running)')
                continue
            dm = re.fullmatch(r'(?P<repo>[\w./-]+)!(?P<iid>\d+)', dep)
            if (ons := self.task_mr_state(o, on)) in (('merged',) if pair in (o.get('mergeAfter') or []) else ('merged', 'closed')) and self.mr_state(dep) == 'opened' and dm:
                rn = dm['repo'].split('/')[-1]
                wt = next((r['checkout'] for r in config.repos() if r.get('checkout')
                           and (r.get('name') == rn or rn in (r.get('aliases') or []))), None) or osp.join(config.conf().repos_root, rn)
                if not osp.exists(wt):
                    res = f'no checkout at {wt} - set repos[].checkout in kit.local.json'
                else:
                    res = self.merge_dep(o, dep, wt)
                if not quiet:
                    self.say(f"MERGE-AFTER {tk}: {on} {ons} -> {dep} : " + ' · '.join(x.strip() for x in str(res).splitlines() if x.strip()))
            elif ons == 'merged' and o.get('holdPromotion') and not quiet and self.mr_state(dep) == 'opened (conflict)':   # no hold: ATTENTION names it below
                self.say(f'HOLD {dep}: it is in conflict with its target: rebase it; {on} is merged, this one is not')
            if dep not in o['mrs']:
                o['mrs'].append(dep)
        if o.get('holdPromotion'):
            rl = self.clear_stale_hold(o)
            if rl and not quiet:
                self.say(rl)
        if o.get('holdPromotion'):
            hp = self.held_past(o)
            if hp:
                if not quiet:
                    self.say(hp)
                return
            self.hold(f"HOLD {tk}: promotion held ({o['holdPromotion']}); release: bossy.py track add -Task {tk} -HoldPromotion ''")
            return
        if any(o.get('routes') or []):
            off = [str(x.get('mr')) for x in o.get('removed') or []] + [b for x in o['routes'] if x for b in x.get('base') or []]
            new = _uniq(r for x in o['routes'] if x for r in self.route_refs(x) if r not in off and r not in o['mrs'])
            if new:
                o['mrs'] += new
                o['routedMrs'] = _uniq(list(o.get('routedMrs') or []) + new)
                self.save(o, run=True)
                self.set_items(tk)
            gone = [str(x.get('to')) for x in o['routes'] if x and not route_target_live(self.waves, x)]
            fixless = not any(o.get('routedMrs') or [])
            now = self.task_status(tk) if gone and fixless else ''
            if self.gone.get(tk):
                self.say(f'DROPPED {tk}: deleted in the tracker, no longer tracked')
                return
            if gone and fixless and self.unread(now):
                self.hold(f'HOLD {tk}: its status was not read, asked again next run')
                return
            shut = tracker.status_is(now, 'closed')
            over = shut and len(gone) == len([x for x in o['routes'] if x])   # nobody waits for that fix: promote keeps the status and ends the record
            if gone and fixless and not shut:
                self.hold(f"DANGLING {tk}: routed to {', '.join(gone)}, which no run or task holds: re-route (bossy.py track route -From {tk} -To <run | task>) "
                          f'or attach its fix MRs (bossy.py track add -Task {tk} -Mrs <ref>)')
                return
            if fixless and not over:
                self.hold(f"HOLD {tk}: routed to {', '.join(str(x.get('to')) for x in o['routes'] if x)}, no new fix MR there yet "
                          f'(one merged already: bossy.py track add -Task {tk} -Mrs <it>)')
                return
        bad = [r for r in o['mrs'] if not MR_REF.fullmatch(str(r))]   # a URL norm_ref cannot map stayed unmerged forever, silently
        if bad:
            self.hold(f"BADREF {tk}: {', '.join(bad)} is no <repo>!<iid> ref: bossy.py track remove -Task {tk} -Mrs <it>, then track add -Task {tk} -Mrs <repo>!<iid>")
            return
        unlisted = ''
        if o.get('discover'):
            if not config.conf().tracker_repos and not o['mrs'] and not quiet:
                self.say(f'CONFIG {tk}: -Discover needs "trackerRepos" in kit.local.json (or register MRs: bossy.py track add -Task {tk} -Mrs <repo>!<iid>)')
            if not o['mrs'] or not o.get('discoveredAt') or _mins(o['discoveredAt']) >= 30:
                und = []
                got = find_task_mrs(tk, recent=bool(o.get('discoveredAt')), undone=und)   # API budget: one search per task, then the shared newest list
                found = [r for r in got or [] if r not in o['mrs']]
                if und:
                    o['reverts'] = _uniq([*(o.get('reverts') or []), *und])
                now = self.task_status(tk) if found else ''
                if got is None:   # no time written: the same search again; what is known is still checked and reported
                    unlisted = f'HOLD {tk}: its MRs were not read ({" ".join(host.LAST_ERROR.split())[:120]}), asked again next run'
                elif found and self.unread(now) and not self.gone.get(tk):   # a new MR of a failed task is marked as its fix below: found again next run
                    unlisted, found = f'HOLD {tk}: its status was not read, asked again next run', []
                if tracker.status_is(now, 'failedTesting'):
                    o['routedMrs'] = _uniq(list(o.get('routedMrs') or []) + found)
                o['mrs'] = _uniq(o['mrs'] + found)
                if not unlisted:
                    o['discoveredAt'] = _stamp()
                    self.save(o, run=True)
            if not o['mrs'] and not unlisted:
                return
            cur = self.task_status(tk)
            if self.gone.get(tk):
                self.say(f'DROPPED {tk}: deleted in the tracker, no longer tracked')
                return
            if not o['mrs'] or self.unread(cur) and not o.get('reopenedAt'):   # reopened: its MRs are still checked, promote holds it
                self.hold(unlisted or f'HOLD {tk}: its status was not read, asked again next run')
                return
            if not tracker.status_is(cur, 'review') and not o.get('reopenedAt'):   # a follow-up round was given its MRs: no 20 min wait
                ig = self.closed_dropped(o, ig)
                if any(self.task_mr_state(o, r) != 'merged' and not (self.task_mr_state(o, r) == 'closed' and r in ig) for r in o['mrs']):
                    o.pop('allMergedAt', None)
                    self.save(o, run=True)
                    return
                if not o.get('allMergedAt'):
                    o['allMergedAt'] = _stamp()
                    self.save(o, run=True)
                    return
                if _mins(o['allMergedAt']) < 20:
                    return
                if not quiet:
                    self.say(f"NOTE {tk}: status '{cur}' was never set to review, but all MRs merged 20+ min ago - completing it")
        if not o['mrs']:
            self.hold(f'HOLD {tk}: no MR registered yet (bossy.py track add -Task {tk} -Mrs <repo>!<iid>)')
            return
        states = {m: self.task_mr_state(o, m) for m in o['mrs']}
        ig = self.closed_dropped(o, ig)
        states = {m: v for m, v in states.items() if not (v == 'closed' and m in ig)}
        if not states:
            self.hold(f'HOLD {tk}: its only MRs are closed and ignored (bossy.py track remove -Task {tk} -Mrs <ref>)')
            return
        failed = [f'{m} {v}' for m, v in states.items() if re.search(r'pipeline (failed|canceled)|closed|conflict', str(v))]
        if failed:
            over = set(states.values()) <= {'closed', 'merged'} and tracker.status_is(self.task_status(tk), 'closed')   # nothing left to do there
            if not quiet and not over:
                self.say(f"ATTENTION {tk}: {', '.join(failed)}")
            return
        if any(v != 'merged' for v in states.values()):
            return
        from bossy.lib import deploys
        off = {m: w for m in states if m not in (o.get('onLine') or []) and (w := deploys.waits_line(m))}
        if on := [m for m in states if m not in off and m not in (o.get('onLine') or [])]:   # there for good: later beats skip the host call
            o['onLine'] = _uniq([*(o.get('onLine') or []), *on])
            self.save(o, run=True)
        if off:   # merged into another feature branch: on no main line, on no server
            self.hold(f"HOLD {tk}: {'; '.join(off.values())}")
            return
        heads = {m: mr_head(m) for m in states if m not in (o.get('reverts') or [])}   # read once: a second answer can be lost
        if blind := [m for m, h in heads.items() if not h]:   # merged, not read: it may be a revert
            self.hold(f"HOLD {tk}: {', '.join(blind)} could not be read, so it may be a revert: asked again next run")
            return
        if und := [m for m, h in heads.items() if is_revert(h.get('title'), tk)]:   # noted as a normal MR: its title could not be read then
            self.say(*(f'NOTE: {r} takes a change of {tk} out: kept as its revert, not as a fix' for r in und))
            o['reverts'] = _uniq([*(o.get('reverts') or []), *und])
            self.save(o, run=True)
        if o.get('reverts') and not tracker.status_is(self.task_status(tk), 'closed') and (rv := taken_out(o, ig))[0]:
            out_by, read = rv
            self.hold(f"HOLD {tk}: its change was taken out by {out_by}: it goes on once a newer MR of it merged in that repo; "
                      f"no revert of this task: bossy.py track remove -Task {tk} -Mrs {out_by}" if read else f'HOLD {tk}: its status was not read ({out_by}, which takes its change out): it goes on once it is read')
            return
        planned = self.planned(o)
        from bossy.lib import outcomes
        if planned:
            hp = self.held_past(o)
            if hp:
                if not quiet:
                    self.say(hp)
                return
            ps = outcomes.plan_stale() or {}
            st = [a for a in planned if ps.get(a)]
            why = f'stale: {", ".join(st)} never joined, run {ps[st[0]]} ended' if st else 'a later batch or wave'
            self.hold(f"HOLD {tk}: MRs merged, planned area(s) {', '.join(planned)} not delivered yet ({why}); dropped for good: "
                      f"bossy.py track add -Task {tk} -HoldPromotion ''")
            return
        short = [r.split('/')[-1] for r in o['mrs']]
        held = []
        for fp in self.wave_files(6):
            w = jsonio.read_json(fp) or {}
            if w.get('running'):
                w = self.wave(w.get('run'), refresh=True) or w
            if w.get('running') and not self.wave_dead(w):
                held += [x for x in w.get('openFindings') or [] if x.get('severity') == 'blocking' and util.mr_ref(x.get('mr')) in short]
        if held:
            self.hold(f"HOLD {tk}: blocking review finding still being fixed ({held[0].get('mr')})")
            return
        if o.get('wave'):
            wj = self.wave(o['wave'], refresh=True)
            if wj is None:
                if not quiet:
                    self.say(f"CONFIG {tk}: wave {o['wave']} has no journal/report (wrong or expired run id) - not holding for it")
            elif wj.get('running') and not self.wave_dead(wj):
                self.hold(f"HOLD {tk}: wave {o['wave']} is still fixing it")
                return
        busy = _uniq(self.in_flight(r) for r in o['mrs'])
        if busy:
            self.hold(f"HOLD {tk}: MRs merged but {', '.join(busy)} still in review/fix")
            return
        if unlisted:
            self.hold(unlisted)
            return
        self.promote(o, ig)

    def promote(self, o, ig):
        """Advance a task through its configured post-merge statuses when eligible."""
        quiet, tk = self.f['quiet'], o['task']
        now = self.task_status(tk)   # never backwards (QA may have closed it)
        if tracker.status_is(now, 'failedTesting'):   # back= skips set_status's forward-only check: a cross-beat cached view could reopen a closed task
            now = self.task_status(tk, fresh=True)
        if self.gone.get(tk):
            self.say(f'DROPPED {tk}: deleted in the tracker, no longer tracked')
            return
        if self.unread(now):   # it may be failed testing with no fix
            self.hold(f'HOLD {tk}: its status was not read, asked again next run')
            return
        if tracker.status_is(now, ['closed', 'inTest']):
            o['done'] = True
            self.save(o, run=True)
            retire_fix(tk)
            if not quiet:
                self.say(f"DONE {tk}: all MRs merged; status '{now}' kept (already past promoted)")
            return
        if tracker.status_is(now, 'failedTesting') and not has_fix(tk, o) or held_back(tk, o, now):
            self.hold(f'HOLD {tk}: {no_fix(tk, o)}')
            return
        todo = list(o.get('onMerged') or [])
        for q in range(len(todo) - 1, -1, -1):
            if tracker.status_is(now, todo[q]):
                todo = todo[q + 1:]
                break
        from bossy.lib import outcomes
        ci = outcomes.ci_task(tk)
        if ci and tracker.status_is(self.task_status(tk, fresh=True), 'onHold'):   # the moves below would lift a person's hold, then close it
            self.hold(f'HOLD {tk}: CI task not closed: it is on hold')
            return
        from crafty.lib import process_gates
        from _kit import steps
        if 'promoted' in todo and not ci and config.conf().tracker_type != 'none' and steps.step_on('steps.tracker.promoted'):   # off: no promote, no doc gate; the move SKIPS and the task is done
            pg = process_gates.process_gate('promote', {'task': tk}) or {}
            if not pg.get('ok') and pg.get('how') == 'builtin:testingDocs' and process_gates.task_doc_link(tk) is False:
                from bossy.lib import task_rollup
                try:   # a parent whose MRs all sit on subtasks with docs
                    dl = task_rollup.parent_doc_links(tk)
                except Exception as e:   # an unreadable subtask: this task only, the pass goes on
                    dl = f"DOCLINKS {tk}: FAILED {str(e).splitlines()[0] if str(e) else type(e).__name__}"
                if dl:
                    self.say(dl)
                    pg = process_gates.process_gate('promote', {'task': tk}) or {}
            if not pg.get('ok'):
                if not quiet:
                    how, why = str(pg.get('how') or ''), str(pg.get('why') or '')
                    w = why if how == 'builtin:testingDocs' and why.startswith('task id not readable') else \
                        'no testing-doc link (process.docs)' if how == 'builtin:testingDocs' else f'steps.policy.gates.promote refused ({how}): {why}'
                    self.say(f"ATTENTION {tk}: MRs merged, {w}: not promoted (devtools.py finish {tk} <testing.md> --ai <ai.md>); MRs {', '.join(o['mrs'])}")
                return
        kept = ''
        back = f"failed testing, fixed by {', '.join(o['routedMrs'] if any(o.get('routedMrs') or []) else o['mrs'])}" if tracker.status_is(now, 'failedTesting') else ''
        for s in todo:
            try:
                sr = str(tracker.set_status(tk, s, back) or '')
            except Exception as e:
                if not quiet:
                    self.say(f"ATTENTION {tk}: could not set status '{s}' (retried next run): {e}")
                return
            if sr.startswith('SKIPPED') and re.search(' owns its code round|, no fix MR marked ', sr):   # not kept for good: retried once that agent is gone, or a fix is there
                self.hold(f'HOLD {tk}: {sr[9:]}')
                return
            if sr.startswith('SKIPPED') and not re.search(r'has no \w+ status', sr):
                kept = sr[9:]
                break
        if kept:
            o['done'], o['doneAt'], o['kept'], o['openedAt'] = True, o.get('doneAt') or _stamp(), kept, opened_at(o['mrs'])   # no doneAt: no live check, no in-test sweep
            self.save(o, run=True)
            self.say(f'KEPT {tk}: {kept}')
            return
        if ci:
            self.set_items(tk)
            cj = outcomes.close_ci_task(tk, ci, list(o['mrs'])) or {}
            if cj.get('state') == 'wait':
                self.hold(f"HOLD {tk}: {cj.get('why')}")
            elif cj.get('state') != 'closed':
                if not quiet:
                    self.say(f"ATTENTION {tk}: {cj.get('why')}")
            else:
                o['done'], o['doneAt'], o['openedAt'] = True, _stamp(), opened_at(o['mrs'])
                self.save(o, run=True)
                self.say(f"DONE {tk}: {cj.get('why')}")
                self.merged = True
            return
        if 'promoted' in (o.get('onMerged') or []) and process_gates.task_doc_link(tk) is not True:
            try:
                cmts = [str(c.get('text') or '') for c in tracker.get_comments(tk) or []]
            except Exception:   # not read is not "none": a second comment would follow
                cmts = None
                self.say(f'ATTENTION {tk}: merged, and its comments could not be read: look whether its how-to-test steps are there')
            pat = str(config.setting('locale.testCommentPattern', r'(?i)how to test|test(ing)? (steps|guide|instructions|doc)|tester guide|live check'))
            if cmts is not None and not any(re.search(pat, c) for c in cmts):
                steps = self.live_steps(o)
                if steps:
                    with contextlib.suppress(Exception):
                        tracker.add_comment(tk, markdown.format_doc('howto-comment', {'steps': steps}))
                    self.say(f"COMMENTED {tk}: posted {len(steps)} how-to-test step(s) from the agent's report (its own testing comment was missing)")
                else:
                    self.say(f'ATTENTION {tk}: merged, but no testing-doc link and no how-to-test steps from its agent - add the testing doc '
                             '(devtools.py finish <id> <testing doc> --ai <ai doc>)')
        o['done'], o['doneAt'], o['openedAt'] = True, _stamp(), opened_at(o['mrs'])
        self.save(o, run=True)
        retire_fix(tk)
        self.set_items(tk)
        self.say(f"DONE {tk}: all {len(o['mrs'])} MRs merged -> status {' -> '.join(o.get('onMerged') or [])}")
        self.merged = True

    @staticmethod
    def live_steps(o):
        """needsLiveCheck of the task's agent results in journals of the last 3 days (newest first)."""
        import json
        from _kit import status
        js = [osp.join(d, 'journal.jsonl') for d in status.workflow_dirs()]
        cut = util.now().timestamp() - 3 * 86400
        js = sorted((j for j in js if osp.exists(j) and osp.getmtime(j) > cut), key=osp.getmtime, reverse=True)
        out = []
        for j in js:
            for line in (jsonio.read_text(j) or '').splitlines():
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                r = x.get('result') if isinstance(x, dict) else None
                if not isinstance(r, dict) or x.get('type') != 'result':
                    continue
                lst = lambda k: r.get(k) if isinstance(r.get(k), list) else []   # a result may carry a bool (done: true)
                mine = any(o['task'] in str(d) for d in lst('done')) or any(norm_ref(m.get('url')) in o['mrs'] for m in lst('mrs') if isinstance(m, dict))
                if mine:
                    out += [str(s) for s in lst('needsLiveCheck')]
        return _uniq(out)


def _lines(x):
    if x is None:
        return []
    return [x] if isinstance(x, str) else [str(y) for y in x]


# ---- rebuild: task records from tagged MRs
def rebuild(t):
    """Rebuild tracking.json by scanning recent tagged MRs across configured repos."""
    tf, f = paths.kit_path('tracking'), t.f
    have = len(jsonio.read_tracking()['tasks'])
    if (have or osp.exists(tf)) and not f['force']:
        t.say(f'tracking holds {have} task(s): nothing to rebuild (-Force merges discovered tasks into it)')
        return
    c = config.conf()
    tag, repos, days = c.tracker_tag, list(c.tracker_repos), util.fparam('track.rebuildDays', 14)
    if not tag or not repos:
        jsonio.update_tracking(lambda x: None)
        t.say(f'rebuilt {tf} with no tasks: discovery needs "trackerRepos" and a tracker tag (tracker.branchTag) in kit.local.json. '
              'Re-add open tasks with: bossy.py track add -Task <id> -Discover')
        return
    since = (util.now() - datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    found = {}
    for r in repos:
        pp = proj_path(r)
        if not pp:
            t.say(f'skip {r} : use <group/repo> or set "gitHostGroup"')
            continue
        for m in host.invoke('mr.list', {'repo': pp, 'search': tag, 'searchIn': 'title,source_branch', 'state': 'all', 'updated_after': since, 'per_page': 100}) or []:
            if not m or m.get('state') == 'closed' or is_revert(m.get('title')):
                continue
            hit = re.search(rf'(?i){re.escape(tag)}(?P<id>[A-Za-z0-9]+)', f"{m.get('source_branch')} {m.get('title')}")
            if hit:
                e = found.setdefault(hit['id'], {'mrs': [], 'states': []})
                e['mrs'].append(f"{r}!{m.get('iid')}")
                e['states'].append(m.get('state'))
    n = n_done = 0
    for i, e in found.items():
        old = t.load(i)
        if old:   # merged into: its hold, routes, wave and dates stay
            off = [x.get('mr') for x in old.get('removed') or [] if isinstance(x, dict)]
            new = [r for r in e['mrs'] if r not in [*(old.get('mrs') or []), *off]]
            if not f['force'] or not new:
                continue
            o = {**old, 'mrs': [*(old.get('mrs') or []), *new]}
            if o.get('done'):
                o['done'], o['reopenedAt'] = False, _stamp()
                for k in ROUND_FIELDS:
                    o.pop(k, None)
        else:
            o = {'task': i, 'mrs': e['mrs'], 'onMerged': ['promoted'], 'discover': True, 'done': False, 'created': _stamp(), 'rebuilt': True}
        if not old and all(s == 'merged' for s in e['states']) and tracker.status_is(t.task_status(i), ['promoted', 'inTest', 'closed']):
            o['done'], o['doneAt'], o['openedAt'] = True, _stamp(), opened_at(o['mrs'])
            n_done += 1
        t.save(o)
        n += 1
        if f['detail']:
            t.say(f"  {i} : {', '.join(o['mrs'])}" + (' (done)' if o['done'] else ''))
    if not osp.exists(tf):
        jsonio.update_tracking(lambda x: None)
    t.say(f'rebuilt {tf} : {n} task(s) from {len(repos)} repo(s) ({n_done} already done; MRs with {tag}<id> updated in the last {days} days)')


# ---- verb: bossy.py track
@cli.aliases(item=['Items'], mrs=['Mr'])
def track(action: Literal['add', 'run', 'show', 'status', 'rebuild', 'ignore', 'remove', 'rollup', 'forget-item', 'route', 'links', 'markers'] = 'show', *,
          since='', reason='', from_='', to='', item: Optional[list] = None, rebuild=False, force=False, task='', mrs: Optional[list] = None, on_merged=None, quiet=False,
          discover=False, merge_after: Optional[list] = None, wave='', detail=False, hold_promotion=None, status=False, all_=False, apply=False, area=''):
    """Manage task-to-MR tracking, automerge re-arming, routes, and tracker promotions."""
    kw = {k: v for k, v in dict(since=since, reason=reason, frm=from_, to=to, item=item or [], rebuild=rebuild, force=force, task=task, mrs=mrs or [],
                                quiet=quiet, discover=discover, merge_after=merge_after or [], wave=wave, detail=detail, status=status, all_=all_,
                                apply=apply, area=area).items() if v not in ('', False, [])}
    if on_merged is not None:
        kw['on_merged'] = on_merged
    if hold_promotion is not None:
        kw['hold_promotion'] = hold_promotion
    util.emit(run_track(action, stream=True, **kw))
    return 0
