"""pokey results: manage tester results.json, workflow delta patches by check id, and held.json markers.
Usage: verb `results patch|hold|saved` (pokey.py VERBS). Exit codes: 0 ok · 1 refused / crash · 2 usage.
Sections: L11-49 rows · L52-272 results"""
import json, os, os.path as osp, re, shutil, sys
from typing import Literal

from _kit.cli import aliases
from _kit.jsonio import read_json, read_text, write_atomic
from _kit.paths import kit_stamp

# ---- rows: a row's keys: testy.js CHECKS_SCHEMA + the keys the workflow adds (kitbag lint RESULT-KEYS keeps them in step)
RESULT_ROW_KEYS = ('id', 'subtask_id', 'case', 'screen', 'result', 'defect', 'knownBug', 'signature', 'cause', 'env_fix', 'what_was_done', 'observed',
                   'evidence', 'attempts', 'window', 'guideId', 'verify', 'flaky', 'firstAttempt', 'notAsWritten')
RESULTS = ('PASS', 'PASS_WITH_NOTE', 'FAIL', 'NOT_TESTED', 'PENDING', 'OUT_OF_SCOPE')   # a check's result, report order; launch CONFIG results -> testy.js CHECKS_SCHEMA enum



def unknown_results(rows):
    """'<id> (<word>)' of every row whose result is none of RESULTS (any case): it would count as nothing and close the task."""
    return [f"{c.get('id') or '?'} ({str(c.get('result') or '').strip() or 'empty'})" for c in rows if isinstance(c, dict) and str(c.get('result') or '').upper() not in RESULTS]


def use_retry_results(d):
    """Adopt scoped results-retry.json as results.json when the initial attempt left no results.json."""
    rj, rr = osp.join(d, 'results.json'), osp.join(d, 'results-retry.json')
    if not osp.exists(rj) and osp.exists(rr):
        shutil.copy2(rr, rj)
        print(f'ADOPTED {rr} as results.json (the first attempt wrote none)')
        sys.stdout.flush()


def _strings(v, at=''):
    """(path, text) of every string a patch's top writes; a list entry by its id, else its index."""
    if isinstance(v, str):
        yield at, v
    for k, x in (v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else []):
        yield from _strings(x, f'{at}.{k}'.lstrip('.') if isinstance(v, dict) else f'{at}[{x.get("id") or k if isinstance(x, dict) else k}]')


def _field_of(finding, texts):
    """The written field a report-level 'a sentence of N words (max M): <excerpt>...' finding came from (its excerpt's words), else ''."""
    m = re.search(r'a sentence of (\d+) words \(max \d+\): (.*?)(?:\.\.\.)?$', finding)
    w = re.findall(r'\w+', m.group(2)) if m else []
    for j in range(3):   # the report may lead with a label (**Saw:**, PASS (re-test:)
        rx = re.compile(r'(?:^|(?<=[.!?|·])\s|\n)[^\w]*' + r'\W*'.join(map(re.escape, w[j:j + 6])))   # at a sentence start of the field (kitbag splits at . ! ? | ·)
        hit = lambda t: (s := rx.search(t)) and len(re.findall(r'\w+', re.split(r'(?<=[.!?|·])\s', t[s.start():].strip())[0])) >= int(m.group(1)) - j - 2
        if len(w) - j >= 3 and (k := next((k for k, t in texts.items() if hit(t)), '')):   # and the field's sentence is that long (labels aside)
            return k
    return ''


# ---- results: patch | hold | saved
def stale_items(run_dir, codes=None):
    """{code: {why, use}} of the items whose folder holds another run's files: rows or publish records only of tasks the item does not have,
    or a file written before run.json `started`; use = the next free folder name."""
    from datetime import datetime
    obj = lambda p: v if isinstance(v := read_json(p), dict) else {}
    run, out = obj(osp.join(run_dir, 'run.json')), {}
    try:
        started = datetime.fromisoformat(str(run.get('started'))).timestamp()
    except ValueError:
        started = 0
    base, n = osp.abspath(run_dir).replace('\\', '/'), 2
    while osp.exists(f'{base}-{n}'):
        n += 1
    for it in run.get('items') or []:
        c = str(it.get('code') or '') if isinstance(it, dict) else ''
        if not c or codes and c not in codes:
            continue
        own = {str(s.get('id') or '') for s in it.get('subtasks') or [] if isinstance(s, dict)} - {''}
        for name, rows, key in (('results.json', 'checks', 'subtask_id'), ('results-retry.json', 'checks', 'subtask_id'),
                                ('finalize.json', 'subtasks', 'id'), ('held.json', '', '')):
            f = osp.join(run_dir, c, name)
            if not osp.isfile(f):
                continue
            got = {str(x.get(key) or '') for x in obj(f).get(rows) or [] if isinstance(x, dict)} - {''}
            why = (f"rows of {', '.join(sorted(got))}, not {', '.join(sorted(own))}" if own and got and not {o.lower() for o in own} & {g.lower() for g in got}
                   else 'written before run.json started' if osp.getmtime(f) < started else '')
            if why:
                out[c] = {'why': f'{c}/{name}: {why}', 'use': f'{base}-{n}'}
                break
    return out


def stale_text(stale):
    """The refusal for stale_items' answer."""
    return (f"STALE RESULTS {'; '.join(x['why'] for x in stale.values())}: another run's files, nothing tested, read or published. "
            f"Use a new folder: {next(iter(stale.values()))['use']} (copy run.json and guides/ only)")


def saved_items(run_dir, code=''):
    """{code: {state, n, pending?}} of the run's items closed on the current deploy, as seat acquire reads them: published (finalize.json
    records every subtask, no failed comment; bugError: its [Bug] failure), partial (a publish cut short: finalize -Code again, no retest)
    or held (held.json; envFixOpen); stale (stale_items: why, use): another run's files, refused; a deploy-log record of the item's MRs on its target (localEnv: none) after its results.json: that round
    is archived (retest archive_round), the item tests afresh. n = saved row counts by result,
    pending = PENDING ids (the follow-up a killed run never added). A resumed testy skips these (dec-stopped); code: that item only."""
    from datetime import datetime, timezone
    from pokey.lib.prepare import deploy_records, last_deploy
    obj = lambda *p: v if isinstance(v := read_json(osp.join(run_dir, *p)), dict) else {}
    run, out = obj('run.json'), {}
    items = [i for i in run.get('items') or [] if isinstance(i, dict) and (not code or i.get('code') == code)] or ([{'code': code}] if code else [])
    stale = stale_items(run_dir, [str(i.get('code') or '') for i in items])
    for it in items:
        c, subs = str(it.get('code') or ''), [s for s in it.get('subtasks') or [] if isinstance(s, dict)]
        if c in stale:
            out[c] = {'state': 'stale', **stale[c]}
            continue
        f = next((osp.join(run_dir, c, n) for n in ('finalize.json', 'held.json') if c and osp.isfile(osp.join(run_dir, c, n))), '')
        if not f:
            continue
        rj = osp.join(run_dir, c, 'results.json')   # the test time, not the publish time
        dep = not it.get('localEnv') and last_deploy([s.get('mrs') or '' for s in subs], str(it.get('target') or run.get('target') or ''), deploy_records())
        if dep and dep > datetime.fromtimestamp(osp.getmtime(rj if osp.isfile(rj) else f), timezone.utc):
            from pokey.lib.retest import archive_round
            print(*archive_round(run_dir, c), file=sys.stderr)   # an earlier deploy's round: the item tests afresh
            continue
        st, extra = 'held', {}
        if f.endswith('finalize.json'):
            recs = {str(r.get('id') or '').lower(): r for r in obj(c, 'finalize.json').get('subtasks') or [] if isinstance(r, dict)}
            done = all(str(s.get('id') or '').lower() in recs for s in subs) and not any(r.get('commentFailed') for r in recs.values())
            st = 'published' if done else 'partial'
            extra = {'bugError': b for r in recs.values() if (b := r.get('bugError'))}   # a finalize rerun records them again
        elif obj(c, 'held.json').get('envFix'):
            extra = {'envFixOpen': True}
        rows = [x for x in obj(c, 'results.json').get('checks') or [] if isinstance(x, dict)]
        n = {}
        for x in rows:
            n[str(x.get('result') or '')] = n.get(str(x.get('result') or ''), 0) + 1
        pend = [str(x.get('id') or '') for x in rows if x.get('result') == 'PENDING']
        out[c] = {'state': st, 'n': n, **extra, **({'pending': pend} if pend else {})}
    return out


@aliases(code=['Item'])
def results(action: Literal['patch', 'hold', 'saved'], *, run_dir, code='', patch='', file='', why='', summary='', env_fix='', results='results.json', check: bool = False):
    """Record a held.json marker or apply a delta patch ({set, add, top}; -Patch '<json>' or -File <json file>: a long patch passes the
    7000-char command cap) to results.json under <run_dir>/<code>; refused: a PASS row whose text says NOT_TESTED, a prose finding the patch
    brings in or a sentence in a field it writes (finalize prose_findings on a copy, before any write), every one named with its field in
    one refusal; older findings print as PROSE lines. An over-cap observed / what_was_done is fitted into an evidence file, not refused;
    -Check: the same verdict, nothing written. saved: one line SAVED <json> (saved_items), no -Code."""
    if action == 'saved':
        return 'SAVED ' + json.dumps(saved_items(run_dir), ensure_ascii=False, separators=(',', ':'))
    if not code:
        raise RuntimeError(f'results {action}: -Code <item code> is required; nothing written')
    d = osp.join(run_dir, code)
    if action == 'hold':   # supervise + workers read it; the time is the script's
        try:
            fix = json.loads(env_fix) if env_fix else None
        except ValueError:
            raise RuntimeError(f'results hold: -EnvFix is not JSON ({env_fix[:60]}); nothing written') from None
        write_atomic(osp.join(d, 'held.json'), json.dumps({'code': code, 'held': why, 'envFix': fix, 'summary': summary,
                                                           'at': kit_stamp()}, indent=2, ensure_ascii=False))
        return f'held {code}: {why}'
    if file and patch:
        raise RuntimeError('results patch: -Patch or -File, not both; nothing written')
    if file and not osp.isfile(file):
        raise RuntimeError(f'results patch: no -File {file}; nothing written')
    p = json.loads((read_text(file) if file else patch) or '{}') or {}
    if not isinstance(p, dict):
        raise RuntimeError('results patch refused: -Patch is a JSON object { set, add, top, force }; nothing written')
    if bad := stale_items(run_dir, [code]):   # a patch would give old rows a new time
        raise RuntimeError(stale_text(bad))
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
           or (k in ('observed', 'what_was_done', 'cause', 'defect') and not (k == 'cause' and not v and row.get('result') not in (None, 'NOT_TESTED')) and isinstance(o, str) and isinstance(v, str) and len(v) < len(o) and o.startswith(v.rstrip('. ')))]   # a re-run cut the [basis] and Note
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
    from pokey.lib.report import KIT_CAUSED_FIX, kit_caused_fails, pass_says_nt
    rows = [seen[i] for i in dict.fromkeys(set_ids + [c['id'] for c in add])]
    if odd := unknown_results([c for c in rows if 'result' in ((st or {}).get(c['id']) or {}) or any(x['id'] == c['id'] and (x is c or 'result' in x) for x in add)]):   # a row whose word it does not write: finalize judges it
        raise RuntimeError(f"results patch refused: result word(s) the kit does not know: {', '.join(odd)}; allowed: {', '.join(RESULTS)}; nothing written")
    said_nt = pass_says_nt(rows, d)
    if said_nt:   # else a publish counts it as passed
        raise RuntimeError(f"results patch refused: status PASS but the text says NOT_TESTED: {', '.join(said_nt)}: set result NOT_TESTED with env_fix, or reword the text; nothing written")
    kc_bad = kit_caused_fails(rows, d)
    if kc_bad:
        raise RuntimeError(f"results patch refused: FAIL citing a console error the kit browser causes: {', '.join(kc_bad)}: {KIT_CAUSED_FIX}; nothing written")
    from pokey.lib.finalize import Unfinished, prose_caps, prose_now
    tmp = f'.patch-check-{os.getpid()}.json'   # judged beside results.json before any write (prose_now reads <d>/<name>)
    try:
        write_atomic(osp.join(d, tmp), json.dumps(r, indent=2, ensure_ascii=False))
        pr, fits = prose_now(run_dir, code, tmp)
        pr, fits = ([x.replace(tmp, osp.basename(results)) for x in v] for v in (pr, fits))
    except Unfinished as e:
        raise RuntimeError(f'results patch: {e}; nothing written; run it again') from e
    except Exception as e:   # a report that cannot render here: finalize -Check still runs it
        if check:
            raise RuntimeError(f'results patch -Check: not checked ({type(e).__name__}: {e})') from e
        pr, fits = [f'not checked ({type(e).__name__}: {e})'], []
    finally:
        if osp.exists(osp.join(d, tmp)):
            os.remove(osp.join(d, tmp))
    keys = {i: set(st[i]) for i in set_ids} | {str(c['id']): set(c) for c in add}   # only the fields this patch writes
    own = [x for x in pr if any(f'checks[{i}].{k} ' in x for i, ks in keys.items() for k in ks)]   # '<file> checks[<id>].<field> "...": <n> words (max <m>)'
    texts = {f'checks[{i}].{k}': v for i, row in [(i, st[i]) for i in set_ids] + [(c['id'], c) for c in add] for k in row if isinstance(v := seen[i].get(k), str)} | dict(_strings(p.get('top') or {}))
    gist = lambda t: re.sub(r'\d+', '#', t)   # a doc-level finding by its kind, not its count
    hint = ('largest:', 'Notes bullets', 'not checked', 'sentence of')   # pointers, not findings
    rest = [x for x in pr if x not in own and not x.startswith(hint)]
    if rest and not p.get('force'):   # a doc-level finding this patch brought in, or a sentence in a field it writes, refuses too: all in one pass
        try:
            was = {gist(x) for x in prose_now(run_dir, code, osp.basename(results))[0]}
        except Unfinished as e:
            raise RuntimeError(f'results patch: {e}; nothing written; run it again') from e
        except Exception:   # the old file cannot be judged: count nothing as brought in
            was = {gist(x) for x in rest}
        own += [x for x in rest if gist(x) not in was or _field_of(x, texts)]
    if own and not p.get('force'):   # one verdict with finalize -Check -FixNames (prose_findings): the patch refuses what it brings in
        named = [f'{fl} ({len(texts[fl].split())} words): {x.split(": ", 1)[-1]}' if (fl := _field_of(x, texts)) else x for x in own]
        named += [x for x in pr if x.startswith('sentence of')] if any(x == y and 'a sentence of' in x for x, y in zip(named, own)) else []   # an unplaced sentence: its report line
        raise RuntimeError(f"results patch refused: {len(own)} finding(s) over the prose limits (templates.md \"Writing standards\": {prose_caps()}): {'; '.join(named)}; nothing written; shorten the fields named above, then patch again (the same patch is the check)")
    if check:   # the same verdict as the patch, nothing written
        return '\n'.join([f'ok {code}: the patch passes the checks (nothing written)'] + kept + [f'{x} (the patch fits it)' for x in fits])
    from pokey.lib.finalize import fit_notes, keep_time
    rr = osp.join(d, 'results-retry.json')
    with keep_time(f, rr):   # tested then (or in the retry), only written now
        write_atomic(f, json.dumps(r, indent=2, ensure_ascii=False))
    if fits:   # the verdict judged the fitted notes: write them fitted too (full text to an evidence file, as -FixNames does)
        failed = 'results patch: written, but fitting the notes failed ({}); run finalize -Check -FixNames'
        try:
            with keep_time(f):
                fits = fit_notes(f, osp.join(d, 'evidence'), code)   # what was really fitted
        except Unfinished as e:
            raise RuntimeError(failed.format(e)) from e
        if not fits:
            raise RuntimeError(failed.format('no note was fitted'))
    return '\n'.join([f"patched {code}: {len(set_ids)} changed, {len(add)} added, {len(r.get('checks') or [])} checks"] + kept
                     + ([f'LIMITS {prose_caps()}'] if pr else []) + [f'PROSE {x} (finalize refuses it: fix it now)' for x in pr] + fits)
