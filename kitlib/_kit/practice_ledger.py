"""The practice ledger (plan P1 / P2 C3): the store (<state>/practice/*.jsonl, each capped at CAP_BYTES with one rotated copy),
the kit's outward actions (record_action; adapters.invoke writes via adapter_action) and the supervise beat's read answers
(tap -> the world spool). Owner turns, judging, the poll tick and the hooks: kitlib/bossy/lib/practice_capture.py.
Sections: L14-56 store · L59-102 actions · L105-181 world (C3)
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library; fails open: a fault goes to the kit fault log)."""
import json, os, re, sys, time
import os.path as osp

CAP_BYTES = 1 << 20   # param-ok: storage bound; ~25 KB/day of turns + actions, so a file plus its .1 copy holds 30+ days
FILES = {'events': 'events.jsonl', 'actions': 'kit-actions.jsonl', 'world': 'world.jsonl', 'spool': 'world-spool.jsonl',
         'observed': 'observed.jsonl'}   # observed: agents' `learn -Kind observed` notes (C4), kept out of the retro's signals


# ---- store: append with rotation, read across the rotated copy
def _file(name):
    from . import paths
    return osp.join(paths.kit_path('practice', create=True), FILES[name])


def append(name, row):
    """One compact line (empty fields dropped); the file past CAP_BYTES becomes <file>.1 first (the older .1 goes)."""
    from .steps import step_on
    if not step_on('steps.learn.practice'):   # off: no store write; the miner finds nothing new
        return
    f = _file(name)
    row = {k: v for k, v in row.items() if v not in (None, '', [], {})}
    line = (json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    try:
        if osp.getsize(f) + len(line) > CAP_BYTES:
            from .locks import try_lock
            fd = try_lock(f + '.lock', stale=10)   # param-ok: stale-lock bound
            if fd is not None:   # one writer rotates; the others append and rotate on a later line
                try:
                    if osp.getsize(f) + len(line) > CAP_BYTES:   # rechecked: another writer may have rotated
                        os.replace(f, f + '.1')
                finally:
                    os.close(fd)
                    os.unlink(f + '.lock')
    except OSError:   # missing, or held open on Windows: the line still goes in
        pass
    with open(f, 'ab', buffering=0) as h:   # one write call per line
        h.write(line)


def read(name, since=''):
    """P2 / P3 read API: rows of 'events' | 'actions', oldest first (the .1 copy, then the live file); since = an ISO stamp floor."""
    rows = []
    for f in (_file(name) + '.1', _file(name)):
        for ln in open(f, encoding='utf-8', errors='replace') if osp.exists(f) else []:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and str(r.get('at', '')) >= since:
                rows.append(r)
    return rows


# ---- actions: the kit's outward writes (C2)
def agent():
    return os.environ.get('CLAUDE_AGENT') or os.environ.get('KIT_AGENT') or ''


def record_action(k, ids=(), sha='', **x):
    """One ledger line {at, k, ids, sha, a (agent; '' = the owner's shell), r (run), **x}; never raises."""
    try:
        from . import log, paths
        who = agent() or ('supervise' if os.environ.get('KIT_API_WHO') else 'main' if os.environ.get('CLAUDECODE') else '')   # '': a person's own shell
        append('actions', {'at': paths.kit_stamp(), 'k': k, 'ids': [str(i) for i in ids if i], 'sha': str(sha or '')[:12], 'a': who,
                           'r': os.environ.get('KIT_RUN', ''), **log.mask({a: b for a, b in x.items() if b not in (None, '')})})
    except Exception as e:   # noqa: BLE001 (fails open: logged)
        fault(e)


ADAPTER_KINDS = {('git-host', 'mr.merge'): 'merge', ('tracker', 'status'): 'tracker.status', ('tracker', 'comment'): 'tracker.comment',
                 ('tracker', 'comment-edit'): 'tracker.comment'}


def adapter_action(kind, verb, a, v):
    """adapters.invoke after a write verb returned: merge (deploy.merge for a deploy MR), tracker status / comment."""
    k = ADAPTER_KINDS.get((kind, verb))
    a = a if isinstance(a, dict) else {}
    tr = sys.modules.get('_kit.tracker')
    if not k or v is None or v is False or (kind == 'tracker' and tr and tr.DRY):   # None: a failed call; a dry run left nothing
        return
    if k == 'merge' and not (isinstance(v, dict) and (v.get('merged') or v.get('state') == 'merged' or a.get('auto'))):   # a failed merge returns the open MR
        return
    if k == 'merge':   # st: merged, or opened while an auto-merge waits on CI
        ref, st = f"{a.get('repo') or ''}!{a.get('n') or ''}", v.get('state') or ('merged' if v.get('merged') else '')
        return record_action('deploy.merge' if a.get('deployMr') else 'merge', [ref], a.get('sha') or v.get('sha') or v.get('merge_commit_sha'), st=st,
                             mc=str(v.get('merge_commit_sha') or v.get('squash_commit_sha') or '')[:12])   # mc: the commit its push pipeline runs on
    record_action(k, [a.get('id')], st=a.get('logical') if k == 'tracker.status' else '')


def fault(e):
    """The kit fault log (kitbag.py faults reads it): one line, never raises."""
    try:
        from . import log
        log.write_log('faults', 'practice-capture', {'harness': 'hook', 'agent': 'practice-capture', 'tool': 'python', 'rc': 1, 'cls': 'practice',
                                                       'sig': f'practice {type(e).__name__}', 'line': str(e)[:200]})
    except Exception:   # noqa: BLE001 (fail open)
        pass


# ---- world (C3): the beat's own host / ci / tracker answers -> person events, attributed against the ledger, deduped
WORLD = {('ci', 'runs'), ('git-host', 'mr.list'), ('git-host', 'mr.get'), ('tracker', 'view')}
HAND = {'web', 'workflow_dispatch', 'manual'}   # a pipeline a person started from the host's page
FAMILY = {'merge': {'merge', 'deploy.merge', 'land'}, 'tracker.status': {'tracker.status'}, 'env.restart': {'env.restart'}}   # id matches
REDO = {**FAMILY, 'push': {'push'}}   # id matches that mark a redo only (a person's push onto an agent's branch is still a person's)
GRACE = 600       # param-ok: ledger write lag; a younger event waits for the next tick
BUCKET = 900      # param-ok: dedupe time bucket of kind + id + sha
KEEP_DAYS = 4     # param-ok: seen keys and the redo look-back; an older event is history, not news


def _t(s):
    from . import clock
    t = clock.parse(str(s)) if s else None
    return t.timestamp() if t else 0.0


def _norm(i):
    """'grp/web!7' and 'web!7' -> 'web!7' (host paths vs short repo names)."""
    return re.sub(r'^.*/', '', str(i))


def world_rows(kind, a, v):
    """One read answer's rows: pipeline | push (ci runs), merge (merged MRs), tracker.status (a task and its subtasks)."""
    repo, out = _norm(a.get('repo') or ''), []
    for x in v if isinstance(v, list) else [v]:
        if not isinstance(x, dict):
            continue
        if kind == 'ci' and x.get('id') and x.get('sha'):
            src = str(x.get('source') or x.get('event') or '')
            out.append({'k': 'push' if src == 'push' else 'pipeline', 'id': f"{repo}:{x.get('ref') or a.get('ref') or ''}" if src == 'push' else f"{repo}#{x['id']}",
                        'sha': str(x['sha'])[:12], 'src': src, 'at': x.get('created_at')})
        elif kind == 'git-host' and x.get('iid') and x.get('merged_at'):
            out.append({'k': 'merge', 'id': f"{repo}!{x['iid']}", 'sha': str(x.get('merge_commit_sha') or x.get('squash_commit_sha') or x.get('sha') or '')[:12],
                        'at': x['merged_at']})
        elif kind == 'tracker':
            out += [{'k': 'tracker.status', 'id': str(t['id']), 'st': str(t['status'])} for t in [x, *(x.get('subtasks') or [])]
                    if isinstance(t, dict) and t.get('id') and t.get('status')]
    return out


def _key(r):
    return f"{r['k']}|{_norm(r['id'])}|{r.get('sha') or r.get('st') or ''}|{int(_t(r.get('at')) // BUCKET)}"   # a tracker row: its status


def _poll_file():
    return osp.join(osp.dirname(_file('world')), 'poll.json')


_KNOWN = {}   # this process's copy of the poll state: tap spools only what the last tick has not seen


def _news(r, now):
    if not _KNOWN:
        from . import jsonio
        _KNOWN.update(jsonio.read_json(_poll_file(), {}) or {'none': 1})
    if r['k'] == 'tracker.status':
        return ((_KNOWN.get('st') or {}).get(r['id']) or {}).get('st') != r['st']
    seen, t = _KNOWN.get('seen') or {}, _t(r.get('at'))
    return now - t < KEEP_DAYS * 86400 and t >= float(_KNOWN.get('since') or 0) - GRACE and _key(r) not in seen and \
        not (r['k'] == 'push' and f"sha|{r.get('sha')}" in seen)


def tap(kind, verb, a, v):
    """adapters.invoke after a read inside a live supervise beat (its ledger file exists): the answer's new world rows -> the spool."""
    ld = os.environ.get('KIT_API_LEDGER')
    if not v or (kind, verb) not in WORLD or not ld or not osp.exists(ld):   # a detached child outliving its beat: not the beat's answer
        return
    try:
        from . import paths
        f, now = _file('spool'), time.time()
        rows = [r for r in world_rows(kind, a if isinstance(a, dict) else {}, v) if _news(r, now)]
        if rows and not (osp.exists(f) and osp.getsize(f) > CAP_BYTES):   # no tick drains it: stop growing
            seen = paths.kit_stamp()
            with open(f, 'ab', buffering=0) as h:   # one write per answer
                h.write(''.join(json.dumps({**r, 'seen': seen}, ensure_ascii=False, separators=(',', ':')) + '\n' for r in rows).encode('utf-8'))
    except Exception as e:   # noqa: BLE001 (fails open: logged)
        fault(e)
