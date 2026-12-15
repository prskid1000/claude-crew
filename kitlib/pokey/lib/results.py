"""pokey results: manage tester results.json, workflow delta patches by check id, and held.json markers.
Usage: verb `results patch|hold` (pokey.py VERBS). Exit codes: 0 ok · 1 refused / crash · 2 usage.
Sections: L11-22 rows · L25-122 results"""
import json, os.path as osp, re, shutil, sys
from typing import Literal

from _kit.cli import aliases
from _kit.jsonio import read_json, read_text, write_atomic
from _kit.paths import kit_stamp

# ---- rows: a row's keys: testy.js CHECKS_SCHEMA + the keys the workflow adds (kitbag lint RESULT-KEYS keeps them in step)
RESULT_ROW_KEYS = ('id', 'subtask_id', 'case', 'screen', 'result', 'defect', 'knownBug', 'signature', 'cause', 'env_fix', 'what_was_done', 'observed',
                   'evidence', 'attempts', 'window', 'guideId', 'verify', 'flaky', 'firstAttempt', 'notAsWritten')


def use_retry_results(d):
    """Adopt scoped results-retry.json as results.json when the initial attempt left no results.json."""
    rj, rr = osp.join(d, 'results.json'), osp.join(d, 'results-retry.json')
    if not osp.exists(rj) and osp.exists(rr):
        shutil.copyfile(rr, rj)
        print(f'ADOPTED {rr} as results.json (the first attempt wrote none)')
        sys.stdout.flush()


# ---- results: patch | hold
@aliases(code=['Item'])
def results(action: Literal['patch', 'hold'], *, run_dir, code, patch='', file='', why='', summary='', env_fix='', results='results.json'):
    """Record a held.json marker or apply a delta patch ({set, add, top}; -Patch '<json>' or -File <json file>: a long patch passes the
    7000-char command cap) to results.json under <run_dir>/<code>; refused: a PASS row whose text says NOT_TESTED, a prose finding the patch
    brings in (finalize prose_findings: notes as -FixNames fits them); older findings print as PROSE lines."""
    d = osp.join(run_dir, code)
    if action == 'hold':   # supervise + workers read it; the time is the script's
        write_atomic(osp.join(d, 'held.json'), json.dumps({'code': code, 'held': why, 'envFix': json.loads(env_fix) if env_fix else None, 'summary': summary,
                                                           'at': kit_stamp()}, indent=2, ensure_ascii=False))
        return f'held {code}: {why}'
    if file and patch:
        raise RuntimeError('results patch: -Patch or -File, not both; nothing written')
    if file and not osp.isfile(file):
        raise RuntimeError(f'results patch: no -File {file}; nothing written')
    p = json.loads((read_text(file) if file else patch) or '{}') or {}
    if not isinstance(p, dict):
        raise RuntimeError('results patch refused: -Patch is a JSON object { set, add, top, force }; nothing written')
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
    kept, merged = [], set()   # evidence on disk the patch leaves out is kept (finalize -FixNames adds files the workflow's copy lacks); a missing file drops
    for i, row in [(i, st[i]) for i in set_ids] + [(c['id'], c) for c in add if c['id'] in seen]:
        if not p.get('force') and 'firstAttempt' not in row and isinstance(row.get('evidence'), list) and isinstance(o := seen[i].get('evidence'), list):
            ex = [x for x in o if str(x) not in set(map(str, row['evidence'])) and any(osp.isfile(osp.join(d, s, str(x))) for s in ('shots', 'evidence'))]
            row['evidence'] = row['evidence'] + ex
            kept += [f'KEPT {i}.evidence {x} (on disk; {{"force": true}} drops it)' for x in ex]
            merged.add(i)
    cut = [f'{i}.{k}' for i, row in [(i, st[i]) for i in set_ids] + [(c['id'], c) for c in add if c['id'] in seen] if 'firstAttempt' not in row   # an adopted retry replaces its row
           for k, v in row.items() if (isinstance(o := seen[i].get(k), list) and isinstance(v, list) and set(map(str, o)) - set(map(str, v)) and not (k == 'evidence' and i in merged))
           or (k in ('observed', 'what_was_done', 'cause', 'defect') and isinstance(o, str) and isinstance(v, str) and len(v) < len(o) and o.startswith(v.rstrip('. ')))]   # a re-run cut the [basis] and Note
    if cut and not p.get('force'):
        raise RuntimeError(f"results patch refused: {', '.join(cut)} would drop evidence or cut text: keep the given items and text ({{\"force\": true}} for a deliberate removal); nothing written")
    for i in set_ids:
        seen[i].update(st[i])
    for c in add:
        if c['id'] in seen:
            seen[c['id']].update(c)
        else:
            r.setdefault('checks', []).append(c)
            seen[c['id']] = c
    r.update(p.get('top') or {})
    from pokey.lib.report import pass_says_nt
    said_nt = pass_says_nt([seen[i] for i in dict.fromkeys(set_ids + [c['id'] for c in add])], d)
    if said_nt:   # else a publish counts it as passed
        raise RuntimeError(f"results patch refused: status PASS but the text says NOT_TESTED: {', '.join(said_nt)}: set result NOT_TESTED with env_fix, or reword the text; nothing written")
    before = read_text(f)
    write_atomic(f, json.dumps(r, indent=2, ensure_ascii=False))
    from pokey.lib.finalize import prose_caps, prose_now
    try:
        pr, fits = prose_now(run_dir, code, osp.basename(results))
    except Exception as e:   # a report that cannot render here: finalize -Check still runs it
        pr, fits = [f'not checked ({type(e).__name__}: {e})'], []
    keys = {i: set(st[i]) for i in set_ids} | {str(c['id']): set(c) for c in add}   # only the fields this patch writes
    own = [x for x in pr if any(f'checks[{i}].{k} ' in x for i, ks in keys.items() for k in ks)]   # '<file> checks[<id>].<field> "...": <n> words (max <m>)'
    gist = lambda t: re.sub(r'\d+', '#', t)   # a doc-level finding by its kind, not its count
    hint = ('largest:', 'Notes bullets', 'not checked', 'sentence of')   # pointers, not findings
    rest = [x for x in pr if x not in own and not x.startswith(hint)]
    if rest and not p.get('force'):   # a doc-level finding (words, bullets, sentence) this patch brought in refuses too
        write_atomic(f, before)   # the old file as -Check judges it: both halves read the file on disk
        try:
            was = {gist(x) for x in prose_now(run_dir, code, osp.basename(results))[0]}
        except Exception:   # the old file cannot be judged: count nothing as brought in
            was = {gist(x) for x in rest}
        finally:
            write_atomic(f, json.dumps(r, indent=2, ensure_ascii=False))
        own += [x for x in rest if gist(x) not in was]
    if own and not p.get('force'):   # one verdict with finalize -Check -FixNames (prose_findings): the patch refuses what it brings in
        write_atomic(f, before)
        raise RuntimeError(f"results patch refused: over the prose limits (templates.md \"Writing standards\": {prose_caps()}): {'; '.join(own + [x for x in pr if x.startswith('sentence of')])}; nothing written; shorten the fields named above, then patch again (the same patch is the check)")
    return '\n'.join([f"patched {code}: {len(set_ids)} changed, {len(add)} added, {len(r.get('checks') or [])} checks"] + kept
                     + ([f'LIMITS {prose_caps()}'] if pr else []) + [f'PROSE {x} (finalize refuses it: fix it now)' for x in pr] + [f'{x} (on -Check -FixNames)' for x in fits])
