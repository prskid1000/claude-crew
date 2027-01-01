"""Tracker status roles: the fixed roles, the transition table, live names per scope, status writes and parent sync (moved from
task_items.py; task_items re-exports the names).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L17-576 status roles"""
import os, re, sys
import os.path as osp

from _kit import tracker
from _kit.config import conf, setting
from _kit.fmt import text_of as _s
from _kit.jsonio import read_state, update_task_index
from _kit.paths import KITLIB, kit_path, task_file
from _kit.stops import Stopped
from crafty.lib.task_items import _d, _warn, tracked_scopes


# ---- status roles: fixed roles, the transition table, live names per scope (owner, 2026-11-19)
STATUS_ROLES = ('open', 'inProgress', 'review', 'failedReview', 'promoted', 'inTest', 'failedTesting', 'closed', 'onHold')   # onHold: no rank, never set
STATUS_RANK = {'open': 0, 'inProgress': 1, 'failedReview': 1, 'failedTesting': 1, 'review': 2, 'promoted': 3, 'inTest': 4, 'closed': 5}
STATUS_EDGES = {'review': ('failedReview', 'inProgress'), 'failedReview': ('inProgress',), 'promoted': ('failedTesting',), 'inTest': ('failedTesting',), 'failedTesting': ('inProgress',)}
_SCOPES = {'roles': {}, 'all': None, 'set': {}, 'loud': set()}


def status_edge(frm, to):
    """Check whether status role transition is allowed (returns True when role is unreadable by kit)."""
    if frm not in STATUS_RANK or to not in STATUS_RANK:
        return True
    return to in STATUS_EDGES.get(frm, ()) or (to not in ('failedReview', 'failedTesting') and STATUS_RANK[to] > STATUS_RANK[frm])


def status_word(name):
    """a status name lowercased with no punctuation or spaces, for matching."""
    return re.sub(r'[\W_]', '', _s(name)).lower()


def scope_roles(scope, refresh=False):
    """Fetch and cache live scope status names mapped by role (cached tracker.statusCacheHours), or None."""
    import json, time
    from _kit import adapters
    from _kit.params import param
    from _kit.paths import kit_stamp
    scope = _s(scope).strip()
    if not scope:
        return None
    tracker._ensure()
    ty = tracker.TYPE
    key = f'{ty}|{scope}'
    if not refresh and key in _SCOPES['roles']:
        return _SCOPES['roles'][key]
    f = osp.join(kit_path('tracker-statuses', create=True), re.sub(r'[^\w.-]', '_', f'{ty}-{scope}') + '.json')
    c = None
    if not refresh and osp.isfile(f) and (time.time() - osp.getmtime(f)) / 3600 < float(param('tracker.statusCacheHours') or 24):
        try:
            c = json.load(open(f, encoding='utf-8-sig'))
        except (OSError, ValueError):
            c = None
    c = c if isinstance(c, dict) else None
    live = [x for x in c.get('statuses') or [] if isinstance(x, dict)] if c else None   # a null / non-object entry (old or test cache) is skipped
    ad = _d(adapters.ADAPTERS.get('tracker', {}).get(ty))
    if not c and not tracker.DRY and ad and (tracker.tr_can('statuses') or ('*' in ad and ty != 'command')):
        try:
            live = [{'name': _s(x.get('name')).strip(), 'type': _s(x.get('type')).lower()} for x in tracker.tr_a('statuses', {'scope': scope}) or [] if _s(_d(x).get('name')).strip()]
        except Exception as e:
            _warn(f"tracker ({ty}): statuses of {scope} not read ({_s(e).splitlines()[0] if _s(e) else e}): default names")
            live = None
        if live:
            with open(f, 'w', encoding='utf-8') as fh:
                json.dump({'scope': scope, 'type': ty, 'at': kit_stamp(), 'statuses': live}, fh, indent=1)
        else:
            live = None
    m = to_scope_roles(scope, live)
    m['fresh'] = not c
    _SCOPES['roles'][key] = m
    return m


def to_scope_roles(scope, live):
    """an override, else the role's default names found live, else (open, closed) the tracker's own type."""
    from _kit.config import vocab
    ov = _d(_d(setting('tracker.statusMap', None)).get(scope))
    st = tracker.statuses()
    roles = {}
    for r in STATUS_ROLES:
        want = ov.get(r) if r in ov else st.get(r)
        want = [_s(x) for x in (want if isinstance(want, list) else [want]) if _s(x).strip()]
        if live is None or r in ov:
            names = want
        else:
            names = [x['name'] for w in (status_word(y) for y in want) for x in live if status_word(x.get('name')) == w]
        roles[r] = list(dict.fromkeys(names))
    oth = ov.get('other') if 'other' in ov else vocab().get('statusOther')
    other = [_s(x) for x in (oth if isinstance(oth, list) else [oth]) if _s(x).strip()]
    known = {status_word(x) for v in roles.values() for x in v} | {status_word(x) for x in other}
    for r, ks in (('open', ('open', 'new', 'unstarted')), ('closed', ('closed', 'done', 'completed'))):   # a name of no role: the tracker's own type
        if live and r not in ov:
            roles[r] += [x['name'] for x in live if x.get('type') in ks and status_word(x.get('name')) not in known]
    known |= {status_word(x) for r in ('open', 'closed') for x in roles[r]}
    return {'scope': scope, 'live': live is not None, 'names': [x.get('name') for x in live or []], 'roles': roles, 'other': other, 'fresh': False,
            'unmapped': [x.get('name') for x in live or [] if status_word(x.get('name')) not in known]}


def label_live(labels):
    """__TrLabelLive: github / gitlab statuses: open, closed, each status label, every role's default name."""
    lp, st = tracker.label_prefix(), tracker.statuses()
    ls = [_s(x)[len(lp):] for x in labels or [] if _s(x).lower().startswith(lp.lower())]
    out = [{'name': _s((st.get('open') or [''])[0]), 'type': 'open'}, {'name': _s((st.get('closed') or [''])[0]), 'type': 'closed'}]
    extra = ls + [(st[r] or [''])[0] for r in st if r not in ('open', 'closed') and not any(x in (st[r] or []) for x in ls)]
    return out + [{'name': x, 'type': 'custom'} for x in extra if x]


def missing_roles(m):
    """Roles a live scope lacks that dead-end the deploy flow: promoted there, inTest not (deploy intest keeps its tasks)."""
    r, ov = _d(m).get('roles') or {}, _d(_d(setting('tracker.statusMap', None)).get(_d(m).get('scope')))
    off = 'inTest' in ov or tracker.status_off('inTest')   # turned off on purpose: statusMap.<list>.inTest null, steps.tracker.inTest off
    return ['inTest'] if _d(m).get('live') and r.get('promoted') and not r.get('inTest') and not off else []


def scopes_check(scopes=None):
    """Every tracked list read live -> ([(scope, unmapped names)], [scopes not read]): the setup -Check row."""
    ms = [scope_roles(sc, refresh=True) or {'scope': sc} for sc in (tracked_scopes() if scopes is None else scopes)]
    return [(m['scope'], m['unmapped']) for m in ms if m.get('unmapped')], [m['scope'] for m in ms if not m.get('live')]


def show_scope_roles(scope):
    """tracker roles [<scope>] (read live; none: every tracked list) -> lines; unmapped names exit 1."""
    scopes = [scope] if scope else tracked_scopes()
    if not scopes:
        print('tracker: usage: tracker roles [<scope: list / project / team id, repo>] (none: tracker.list + trackerLists)')
        sys.exit(2)
    lines, bad = [], 0
    for sc in scopes:
        m = scope_roles(sc, refresh=True) or {}
        lines += [f"scope {m['scope']} ({tracker.TYPE}, {'live names' if m['live'] else 'default names: no live list'}):"]
        lines += ['  {0:<14} {1}'.format(r, ' / '.join(v) if v else '- (step skipped)') for r, v in m['roles'].items()]
        o = [x for x in m['names'] if x in m['other']]
        if o:
            lines.append('  {0:<14} {1}'.format('other (no role)', ' / '.join(o)))
        lines += [f"MISSING ROLE {r} in scope {m['scope']}: its promoted tasks never reach {r} (deploy intest keeps them); add the status on the board or tracker.statusMap.{m['scope']}.{r}" for r in missing_roles(m)]
        if m['unmapped']:
            bad += 1
            lines.append(f"UNMAPPED: {', '.join(m['unmapped'])}: kit.local.json tracker.statusMap.{m['scope']}.<role> (or .other)")
    if bad:
        print('\n'.join(lines))
        sys.exit(1)
    return lines


def scope_watch():
    """Return one WATCH flag per cached tracker scope with unmapped live status names (UNMAPPED STATUS) or a dead-end role (MISSING ROLE)."""
    return [{'what': f"UNMAPPED STATUS tracker scope {m['scope']}: status(es) {', '.join(repr(x) for x in m['unmapped'])} map to no role",
             'action': f"kit.local.json tracker.statusMap.{m['scope']}.<role> = '<name>' (.other: names that are no role); check: crafty.py tracker roles {m['scope']}"}
            for m in cached_scope_roles() if m.get('unmapped')] + \
        [{'what': f"MISSING ROLE {r} in tracker scope {m['scope']}: its statuses ({', '.join(m.get('names') or [])}) have none for {r}; deploy intest keeps its promoted tasks",
          'action': f"the owner adds a {r} status to that list, or kit.local.json tracker.statusMap.{m['scope']}.{r} = '<name>'; check: crafty.py tracker roles {m['scope']}"}
         for m in cached_scope_roles() for r in missing_roles(m)]


def failed_live(ids, trk, cache):
    """ids still back in the dev flow (a cached view -> the live role decides; the live view renews the cache)."""
    from _kit.paths import kit_stamp

    def bk(i, st, sc=''):
        return tracker.status_is(st, 'failedTesting', sc) or (_d(trk.get(i)).get('done') and tracker.status_is(st, 'inProgress', sc))
    out = []
    for i in ids:
        if not bk(i, _s(_d(cache.get(i)).get('st'))):
            continue
        try:
            tracker.clear_memo(i)
            lv = _d(tracker.get_task(i))
        except Exception:
            lv = {}
        if lv.get('status'):
            cache[i] = {'at': kit_stamp(), 'st': _s(lv['status'])}
            if not bk(i, _s(lv['status']), _s(lv.get('list'))):
                continue
        out.append(i)
    return out


def cached_scope_roles():
    """Return cached status-role mappings for all scopes of active tracker type."""
    import glob, json
    if _SCOPES['all'] is None:
        tracker._ensure()
        sc = []
        for f in glob.glob(osp.join(kit_path('tracker-statuses'), f'{tracker.TYPE}-*.json')):
            try:
                s = _s(json.load(open(f, encoding='utf-8-sig')).get('scope'))
            except (OSError, ValueError, AttributeError):
                s = ''
            if s:
                sc.append(s)
        _SCOPES['all'] = [m for m in (scope_roles(s) for s in sc) if m]
    return _SCOPES['all']


def scope_status(scope, status):
    """Validate a raw status name against scope's live status list (returns '' if valid)."""
    if not scope or status in tracker.statuses():
        return ''
    m = scope_roles(scope)
    if not m or not m['names'] or any(status_word(x) == status_word(status) for x in m['names']):
        return ''
    return f"scope {scope} has no status '{status}' (its statuses: {', '.join(m['names'])}; a kit role: crafty.py tracker roles {scope})"


def role_names(role, scope=''):
    """Return status names mapped to role within scope (or default names if unconfigured)."""
    m = scope_roles(scope) if scope else None
    if m and role in m['roles']:
        return list(m['roles'][role])
    return [x for x in tracker.statuses().get(role) or [] if x]


def _role_of(roles, name):
    w = status_word(name)
    return next((k for k, v in roles.items() if any(status_word(x) == w for x in v or [])), '')


def tracker_status_key(name, scope=''):
    """Get-TrackerStatusKey: a live name -> its role: the task's scope (re-read once), the default names, any cached scope; '' = none."""
    if not _s(name).strip():
        return ''
    m = scope_roles(scope) if scope else None
    if m:
        k = _role_of(m['roles'], name)
        if not k and m['live'] and not m['fresh'] and name not in m['other']:
            k = _role_of((scope_roles(scope, refresh=True) or {}).get('roles') or {}, name)
        if k:
            return k
    k = _role_of(tracker.statuses(), name)
    if k:
        return k
    return next((k for k in (_role_of(m['roles'], name) for m in cached_scope_roles()) if k), '')


def status_writer():
    """Return current non-privileged writer agent ID (or '' for coordinator, supervise, human)."""
    from _kit.log import who
    a = _s(_d(who()).get('agent'))
    return a if a and not re.match(r'^(main|coordinator|supervise)$', a, re.I) else ''


def open_subtasks(was):
    """The open subtasks a parent's status follows ([]: it sets its own; also when one is held or has a status the kit does not know)."""
    sc = _s(_d(was).get('list'))
    subs = [s for s in _d(was).get('subtasks') or [] if _d(s).get('id')]
    opn = [s for s in subs if not tracker.status_is(_s(s.get('status')), 'closed', sc)]
    return [] if any(tracker_status_key(_s(s.get('status')), sc) in ('', 'onHold') for s in subs) else opn


def unmapped_status(name, scope=''):
    """One loud UNMAPPED STATUS line per name and scope (stderr), never a silent skip; returns it."""
    ln = f"UNMAPPED STATUS {name} (list {scope or '?'}): no kit role; crafty.py tracker roles {scope}, then tracker.statuses.<role> or tracker.statusMap.<list>.<role>"
    if (name, scope) not in _SCOPES['loud']:
        _SCOPES['loud'].add((name, scope))
        print(ln, file=sys.stderr)
    return ln


def back_reopen(status, cur, back):
    """A -Back move from a later role back to a code role (open, inProgress, failedReview, failedTesting): a QA reopen."""
    return bool(back) and STATUS_RANK.get(status, 9) <= STATUS_RANK['inProgress'] < STATUS_RANK.get(cur, -1)


def status_write(id, status, back, was):
    """Check if status update should be skipped (returning UNCHANGED / SKIPPED reason, or '' to proceed)."""
    from _kit.leases import live
    was = _d(was)
    from crafty.lib.task_items import group_parent
    if group_parent(was.get('name')):
        return f'SKIPPED: {id} is a category group, not a feature: the kit sets no status on it'
    sc = _s(was.get('list'))
    cur = tracker_status_key(_s(was.get('status')), sc) if was.get('status') else ''
    if status == cur or (not cur and _s(_SCOPES['set'].get(id)) == status):
        return f'UNCHANGED: {id} status {status} (no write)'
    ag = status_writer()
    own = _s(_d(read_state(task_file(id))).get('statusOwner')) if ag and cur in ('inProgress', 'review', 'failedReview') else ''
    if own and own != ag and live({'agent': own}):
        return f"SKIPPED: {id} kept '{was.get('status')}': {own} owns its code round, not {ag}"
    if not back and cur and not status_edge(cur, status):
        return f"SKIPPED: {id} kept '{was.get('status')}': {cur} -> {status} is no role transition (a new code round on it: -Back '<why>')"
    if not back and status in ('promoted', 'inTest') and was.get('status'):
        from _kit.jsonio import read_tracking
        from bossy.lib import track
        o = _d(read_tracking()['tasks'].get(_s(id)))
        if track.held_back(_s(id), o, _s(was.get('status')), sc, was):
            return f"SKIPPED: {id} kept '{was.get('status')}': {track.no_fix(id, o)}"
    held = parent_hold(id, was) if status == 'inTest' else ''
    if held:
        return f'SKIPPED: {id} not set to inTest: {held}'
    opn = open_subtasks(was)
    if status == 'failedTesting' or back_reopen(status, cur, back) or not opn:   # a QA reopen of a parent: its open subtasks never block it
        return ''
    sy = sync_tracker_parent(parent_id=id, back=back, asked=status)
    if _s(sy).endswith(f'-> {tracker.resolve_status(status)} (follows its open subtasks)'):
        return f'MOVED: {id} set to {status} by its open subtasks ({sy})'   # not SKIPPED: the caller sees it moved
    return f"SKIPPED: {id} not set to {status}: it follows its {len(opn)} open subtask(s){f' ({sy})' if sy else ''}"


def parent_hold(id, view):
    """'promotion held: <why>' when a parent's own track record holds it out of inTest (a done record too), whatever its subtasks
    say; '' for a task whose view lists none. The one rule of the rollup, the direct write and deploy intest's dry run."""
    from _kit.jsonio import read_tracking
    h = '' if _d(view).get('subtasks') == [] else _s(_d(read_tracking()['tasks'].get(_s(id))).get('holdPromotion'))   # no view: held
    return f'promotion held: {h}' if h else ''


def _closed_mr(ref):
    """Closed without merging, asked live; False when the host gives no answer."""
    from _kit import host
    r, _, n = ref.rpartition('!')
    try:
        return _d(host.invoke('mr.get', {'repo': host.host_project(r, raw=True), 'n': n}, no_memo=True)).get('state') == 'closed'
    except Exception:
        return False


def _production_only(repo, branch):
    """A deploy branch that only production targets take: its MRs never reach a test env. Never a main line (a repo may deploy production from it)."""
    from _kit import host
    from bossy.lib.deploys import no_test_rx
    ds = [_d(d) for d in host.repo_conf(repo, 'deploys', []) or [] if branch and _d(d).get('branch') == branch]
    return bool(ds) and branch not in host.main_lines(repo) and all(re.search(no_test_rx(intest=True), _s(d.get('target')), re.I) for d in ds)


def task_merged_mrs(id, record=None):
    """The merged MRs (trackerRepos) that carry the task's tag, in the title, else in the branch, and that its track record lacks (tracked,
    routed, taken off and ignored ones are known); none that only production gets. None when a read gave no answer: never "none there"."""
    from _kit import host
    c, out, record = conf(), [], record or {}
    tag = f'{c.tracker_tag}{id}'
    rx = re.compile(rf'(?i)(?<![a-z0-9]){re.escape(tag)}(?![a-z0-9])')
    named = re.compile(rf'(?i)(?<![a-z0-9]){re.escape(c.tracker_tag)}[a-z0-9]') if c.tracker_tag else None
    for r in c.tracker_repos or []:
        q, rows = {'repo': host.host_project(r, raw=True), 'state': 'merged', 'per_page': 100}, []
        for a in ({**q, 'search': tag}, q):   # a host's search reads no branch name: the newest 100 too (one memoised list for every task)
            got = host.invoke('mr.list', a)
            if got is None:
                return None
            rows += [m for m in got if _d(m).get('iid')]
        for m in {str(m['iid']): m for m in rows}.values():
            t = _s(m.get('title'))
            mine = rx.search(t) or not (named and named.search(t)) and rx.search(_s(m.get('source_branch')))
            if mine and not _production_only(r, _s(m.get('target_branch'))):
                out.append(f"{r}!{m['iid']}")
    if out:
        off = [_d(x).get('mr') for x in record.get('removed') or []] + list(_d(_d(read_state(kit_path('mr-ignore'))).get('mrs')))
        known = host.mr_keys([m for m in [*(record.get('mrs') or []), *(record.get('routedMrs') or []), *off] if m])
        out = [m for m in out if host.mr_keys([m])[0] not in known]
    return list(dict.fromkeys(out))


def in_test_write(id, raw, status, proof, scope, say=True):
    """an inTest alias is refused without a deploy proof ('deploy-intest' or a deploy-log record listing its MRs, the merged ones its
    record lacks too)."""
    import datetime as dt
    from _kit.host import mr_keys
    from _kit.jsonio import read_tracking
    from _kit.log import read_log
    rk = status if status in tracker.statuses() else tracker_status_key(raw, scope)
    if say and rk and rk != raw:
        print(f"tracker: status '{raw}' -> {rk}")
    if rk != 'inTest':
        return status
    p = _s(proof).strip()
    if proof != 'deploy-intest':
        recs = [r for r in read_log(['deploy-log'], dt.datetime.now() - dt.timedelta(days=30))   # param-ok: lookback for a proof id
                if r.get('event') == 'record' and p and (_s(r.get('target')).lower() == p.lower() or _s(r.get('at')) == p)]
        if not recs:
            raise RuntimeError(f'tracker: {id} not set: inTest only after a deploy: use promoted for merged work (deploy intest, or -Deployed <deploy record: its target or time>)')
        tf = _d(read_state(task_file(id)))
        rec = tf['track'] if isinstance(tf.get('track'), dict) else _d(_d(_d(read_tracking()).get('tasks')).get(id))
        mine = list(dict.fromkeys(mr_keys(rec.get('mrs') or [])))
        listed = mr_keys([m for r in recs for m in (r.get('mrs') or [])])
        miss = [m for m in mine if m not in listed]
        shut = [m for m in miss if _closed_mr(m)]
        miss = miss if len(shut) == len(mine) else [m for m in miss if m not in shut]   # all closed: nothing shipped
        if miss:
            raise RuntimeError(f"tracker: {id} not set: no deploy record of '{p}' lists its MR(s) {', '.join(miss)}: deploy record -Env <target> -Mrs ... first")
        new = task_merged_mrs(id, rec)
        if new is None:
            raise RuntimeError(f'tracker: {id} not set: its merged MRs were not read (the host gave no answer): try again')
        new = [m for m in new if mr_keys([m])[0] not in listed]
        if new:
            raise RuntimeError(f"tracker: {id} not set: {', '.join(new)} merged with its tag, not in its record, and no deploy record of '{p}' lists it: "
                               f"bossy.py track add -Task {id} -Mrs {','.join(new)}, then deploy record -Env <target> -Mrs ... first")
    return 'inTest'


def send_queued_status(id, status, back=''):
    """a queued status checked again when sent, with the -Back it was queued with; a task that cannot be read raises: the outbox keeps the entry."""
    tracker.clear_memo(id)
    try:
        w = tracker.get_task(id)
    except Stopped:
        raise
    except Exception as e:   # 'timed out': the outbox's word for try again
        raise RuntimeError(f'tracker view {id}: timed out or no answer ({e}): its status is not checked, nothing sent') from e
    if not _d(w).get('status') and tracker.tr_can('view'):   # no view: get_task's empty stub
        raise RuntimeError(f'tracker view {id}: no answer (timed out or no such task): its status is not checked, nothing sent')
    sk = status_write(id, status, back, w)
    if sk:
        return f'dropped: {sk}'
    r = tracker._set_status_raw(id, status, _s(_d(w).get('list')))
    complete_status_write(id, status, r, w, back)
    return r


def kit_wrote(id, status):
    """finalize reads it: the kit's own status write is no person's move."""
    from _kit.paths import kit_stamp
    update_task_index(id, lambda x: x.update(kitStatus=status, kitStatusAt=kit_stamp()))


def complete_status_write(id, status, r, was, back):
    """this process's memo, the round's owner, inTestAt, then the parent follows its children."""
    from _kit.paths import kit_stamp
    if re.match(r'^QUEUED', _s(r)) or tracker.DRY:
        return
    _SCOPES['set'][id] = status
    was = _d(was)
    ag = status_writer()
    try:
        tf = task_file(id)
        x0 = _d(read_state(tf))
        kit_wrote(id, status)
        cur = tracker_status_key(_s(was.get('status')), _s(was.get('list'))) if was.get('status') else ''
        if (status == 'failedTesting' or back_reopen(status, cur, back)) and open_subtasks(was):   # the rollup never lifts a QA reopen; a subtask's move does; out of failed testing its fix
            update_task_index(id, lambda x: x.__setitem__('backAt', kit_stamp()))
        elif status in ('promoted', 'inTest', 'closed') and x0.get('backAt'):
            update_task_index(id, lambda x: x.pop('backAt', None))
        if status == 'failedTesting' or cur == 'failedTesting' and status in ('open', 'inProgress', 'failedReview', 'review', 'onHold'):   # or a person set it
            update_task_index(id, lambda x: x.__setitem__('failedQa', True))   # track.failed_at: its fix round answers its parent's failure too
        elif status in ('promoted', 'inTest', 'closed') and x0.get('failedQa'):
            update_task_index(id, lambda x: x.pop('failedQa', None))
        if status in ('promoted', 'inTest', 'closed') and x0.get('statusOwner'):
            update_task_index(id, lambda x: x.pop('statusOwner', None))
        elif ag and status in ('inProgress', 'review') and (back or not x0.get('statusOwner')):
            update_task_index(id, lambda x: x.__setitem__('statusOwner', ag))
        nm = bool(status == 'inTest' and was and tracker.mine_only() and tracker.me() and not tracker.assigned(was.get('assignees')))
        if status == 'inTest':
            def ch(x):
                x['inTestAt'] = kit_stamp()
                if nm:
                    x['notMine'] = True
                else:
                    x.pop('notMine', None)
            update_task_index(id, ch)
        elif _d(read_state(tf)).get('inTestAt'):
            update_task_index(id, lambda x: x.pop('inTestAt', None))
    except Exception as e:
        _warn(f'tracker: round owner of {id} not kept: {e}')
    if status == 'promoted':
        promoted_live_check(id)
    if was.get('parent'):
        sync_tracker_parent(id, tracker.resolve_status(status), _s(was['parent']), reopen=tracker.status_is(_s(was.get('status')), 'closed'))


def promoted_live_check(id):
    """A promoted task whose MRs went live before it was promoted moves to inTest now: due for supervise's named retry, and
    one detached deploy intest -Task for every due task (the deploy already ran on a person's word; its probe is the proof)."""
    import datetime, json, time
    from _kit import jsonio, os_, proc
    from _kit.params import param
    from _kit.paths import kit_stamp
    try:
        jsonio.set_task_fields(id, {'inTestDue': kit_stamp('stored')})
        pf = osp.join(kit_path('deploys', create=True), 'intest-promote.json')
        pj, now = _d(jsonio.read_json(pf)), time.time()
        busy = now - float(pj.get('at') or 0) < 120 or proc.pid_alive(pj.get('pid'), pj.get('start'))   # POSIX: the pid is the exited sh launcher; param-ok: 120 s launch debounce, no tunable
        if not os.environ.get('KIT_TESTS_SNAPSHOT') and not busy:   # one child at a time; a later promote stays due for supervise
            cut = kit_stamp('stored', datetime.datetime.fromtimestamp(now - 3600 * float(param('deploy.inTestDueHours') or 24), datetime.timezone.utc))
            due = sorted(k for k, t in jsonio.read_tracking()['tasks'].items() if str(_d(t).get('inTestDue') or '') > cut) or [id]
            pid = os_.start_detached(proc.python_exe(), ['-X', 'utf8', osp.join(KITLIB, 'bossy', 'bossy.py'), 'deploy', 'intest', '-Apply', '-Quiet', '-Task', ','.join(due)])
            jsonio.write_atomic(pf, json.dumps({'pid': pid, 'start': proc.pid_start(pid), 'at': now}))
    except Exception as e:
        _warn(f'tracker: in-test check of {id} not started (supervise retries it): {e}')


def parent_status_target(parent_key, child_keys, new_child=False, reopen=False):
    """Derive target parent status role from least-advanced open subtask (reopening closed parents on new children); a held
    subtask: no guess (as an unknown one); a held parent moves only to inTest, once every open subtask is in test (owner 2026-12-21)."""
    opn = [k for k in child_keys if k and k in STATUS_RANK and k != 'closed']
    if 'onHold' in child_keys:
        return ''
    if parent_key == 'onHold':
        return 'inTest' if opn and all(STATUS_RANK[k] == STATUS_RANK['inTest'] for k in opn) else ''
    if parent_key not in STATUS_RANK:
        return ''
    if not opn:
        return ''
    t = sorted(opn, key=lambda k: STATUS_RANK[k])[0]
    if t in ('failedTesting', 'failedReview'):
        t = 'inProgress'
    go = (new_child or reopen) if parent_key == 'closed' else STATUS_RANK[t] != STATUS_RANK[parent_key]
    return t if go and t != parent_key else ''


def tracker_key(id):
    """'...#id' and the branch tag cut -> the bare id."""
    v = re.sub(r'^.*#', '', _s(id).strip())
    tag = conf().tracker_tag
    return re.sub('^' + re.escape(tag), '', v, flags=re.I) if tag else v


def sync_tracker_parent(child_id='', child_status='', parent_id='', new_child=False, reopen=False, dry_run=False, depth=0, back='', asked=''):
    """Sync-TrackerParent: the parent follows its open subtasks, out of failed testing only with a fix (track.answered) or on a person's word (back, for the role asked); dry_run returns the plan; never raises."""
    from _kit.log import write_log
    if tracker.DRY or depth > 3:
        return None
    try:
        if not parent_id and child_id:
            parent_id = _s(_d(tracker.get_task(child_id)).get('parent'))
        if not parent_id:
            return None
        tracker.clear_memo(parent_id)
        p = _d(tracker.get_task(parent_id))
        from crafty.lib.task_items import group_parent
        if not p.get('name') or group_parent(p['name']):
            return None
        names, found, sc = [], False, _s(p.get('list'))
        for s in p.get('subtasks') or []:
            if child_status and child_id and tracker_key(_d(s).get('id')) == tracker_key(child_id):
                found = True
                names.append(child_status)
            else:
                names.append(_s(_d(s).get('status')))
        if child_status and child_id and not found:
            real = _s(_d(tracker.get_task(child_id)).get('parent'))
            if real and tracker_key(real) != tracker_key(parent_id):
                return None   # filed elsewhere (a subtask parent: under its group): not this parent's subtask
            names.append(child_status)
        keys = [tracker_status_key(n, sc) for n in names]   # the parent's list: its type fallback too
        if any(not k for k in keys):
            for n in [n for n, k in zip(names, keys) if not k]:
                unmapped_status(n, sc)
            return None   # a subtask status the kit does not know: guess nothing, say it
        frm = tracker_status_key(_s(p.get('status')), _s(p.get('list')))
        t = parent_status_target(frm, keys, new_child, reopen)
        if not t or tracker.status_off(t) or (_s(p.get('list')) and not role_names(t, _s(p.get('list')))):
            return None
        back = back if asked in ('promoted', 'inTest') or t == asked else ''   # a word for review lifts it to review only
        at = _s(_d(read_state(task_file(parent_id))).get('backAt'))
        failed = frm == 'failedTesting'   # any move: open is no way round
        if failed and not back:
            from _kit.jsonio import read_tracking
            from bossy.lib import track
            if not track.answered(parent_id, [_s(_d(s).get('id')) for s in p.get('subtasks') or []] + [child_id], at):
                print(f"tracker: parent {parent_id} kept '{p.get('status')}': {track.no_fix(parent_id, _d(read_tracking()['tasks'].get(_s(parent_id))))}")
                return None
        if at and not failed and not back:   # a QA reopen (-Back): held until one of its subtasks moves
            if not child_id or dry_run:
                return None
            update_task_index(parent_id, lambda x: x.pop('backAt', None))
        held = parent_hold(parent_id, {'subtasks': names}) if t == 'inTest' else ''
        if held:   # its subtasks move on without it
            print(f"tracker: parent {parent_id} kept '{p.get('status')}': not set to inTest: {held}")
            return None
        plan = f"parent {parent_id}: {p.get('status')} -> {tracker.resolve_status(t)} (follows its open subtasks)"
        if dry_run:
            return plan
        r = tracker.write('status', parent_id, asked if back else t, lambda: tracker._set_status_raw(parent_id, t, _s(p.get('list'))), back, was=_s(p.get('status')))   # queued: the role he asked, dropped when somebody moved it since
        if not re.match(r'^QUEUED', _s(r)):
            kit_wrote(parent_id, t)
        if at and (failed or back) and not _s(r).startswith('QUEUED'):   # queued: its replay asks again
            update_task_index(parent_id, lambda x: x.pop('backAt', None))
        write_log('calls', 'parent-status', {'task': parent_id, 'from': _s(p.get('status')), 'to': t})
        print(f'tracker: {plan}')
        if p.get('parent'):
            sync_tracker_parent(parent_id, tracker.resolve_status(t), _s(p['parent']), depth=depth + 1)
        return plan
    except Exception as e:
        _warn(f"tracker: parent status of {parent_id} not synced: {_s(e).split(chr(10))[0]}")
        return None
