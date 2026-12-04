"""pokey results: results.json written once (the tester); the workflow's changes as deltas by check id; held.json by the script
(pokey.py L1316-1355). Usage: verb `results patch|hold` (pokey.py VERBS). Exit codes: 0 ok · 1 refused / crash · 2 usage.
Sections: L11 rows · L25 results"""
import json, os.path as osp, shutil, sys
from typing import Literal

from _kit.cli import aliases
from _kit.jsonio import read_json, write_atomic
from _kit.paths import kit_stamp

# ---- rows: a row's keys: testy.js CHECKS_SCHEMA + the keys the workflow adds (kitbag lint RESULT-KEYS keeps them in step)
RESULT_ROW_KEYS = ('id', 'subtask_id', 'case', 'screen', 'result', 'defect', 'knownBug', 'signature', 'cause', 'env_fix', 'what_was_done', 'observed',
                   'evidence', 'attempts', 'window', 'guideId', 'verify', 'flaky', 'firstAttempt')


def use_retry_results(d):
    """Use-KitRetryResults: a scoped retry's file is the item's result when the first attempt wrote no results.json."""
    rj, rr = osp.join(d, 'results.json'), osp.join(d, 'results-retry.json')
    if not osp.exists(rj) and osp.exists(rr):
        shutil.copyfile(rr, rj)
        print(f'ADOPTED {rr} as results.json (the first attempt wrote none)')
        sys.stdout.flush()


# ---- results: patch | hold
@aliases(code=['Item'])
def results(action: Literal['patch', 'hold'], *, run_dir, code, patch='', why='', summary='', env_fix='', results='results.json'):
    """Invoke-Results: patch = { set: { <id>: { <field>: <value> } }, add: [<rows>], top: { findings, setup_changes, data_created } }."""
    d = osp.join(run_dir, code)
    if action == 'hold':   # supervise + workers read it; the time is the script's
        write_atomic(osp.join(d, 'held.json'), json.dumps({'code': code, 'held': why, 'envFix': json.loads(env_fix) if env_fix else None, 'summary': summary,
                                                           'at': kit_stamp()}, indent=2, ensure_ascii=False))
        return f'held {code}: {why}'
    p = json.loads(patch or '{}') or {}
    if not isinstance(p, dict):
        raise RuntimeError('results patch refused: -Patch is a JSON object { set, add, top }; nothing written')
    f = osp.join(d, osp.basename(results))
    add = [x for x in (p.get('add') or []) if x is not None]
    if osp.basename(results) == 'results.json':
        use_retry_results(d)
    if not osp.exists(f):
        raise RuntimeError(f'results patch: no {f} (the tester writes it first)')
    r = read_json(f)
    if not isinstance(r, dict):
        raise RuntimeError(f'results patch: {f} is not a JSON object (unreadable or empty); nothing written')
    st = p.get('set')
    bad = list(dict.fromkeys(k for c in add + (list(st.values()) if isinstance(st, dict) else []) if isinstance(c, dict) for k in c if k not in RESULT_ROW_KEYS))
    if bad:
        raise RuntimeError(f"results patch refused: unknown row key(s) {', '.join(bad)} (testy.js CHECKS_SCHEMA); nothing written")
    if any(not (isinstance(c, dict) and str(c.get('id') or '')) for c in add) or (st and not (isinstance(st, dict) and all(isinstance(v, dict) for v in st.values()))):
        raise RuntimeError('results patch refused: add rows need an id; to change fields of a check use set: { <id>: { <field>: <value> } }; nothing written')
    seen = {}
    for c in r.get('checks') or []:   # unique ids as the workflow makes them (testy.js run-item): a, b ... suffix, guideId
        cid = str(c.get('id') or 'check')
        n, k = cid, 1
        while n in seen:
            n, k = f'{cid}{chr(97 + k)}', k + 1
        if n != cid:
            c['guideId'] = cid
        c['id'] = n
        seen[n] = c
    set_ids = list(st) if st else []
    miss = [i for i in set_ids if i not in seen]
    if miss:
        raise RuntimeError(f"results patch refused: no check {', '.join(miss)} in {f}; nothing written")
    for i in set_ids:
        seen[i].update(st[i])
    for c in add:
        if c['id'] in seen:
            seen[c['id']].update(c)
        else:
            r.setdefault('checks', []).append(c)
            seen[c['id']] = c
    r.update(p.get('top') or {})
    write_atomic(f, json.dumps(r, indent=2, ensure_ascii=False))
    return f"patched {code}: {len(set_ids)} changed, {len(add)} added, {len(r.get('checks') or [])} checks"
