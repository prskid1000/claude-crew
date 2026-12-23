"""kitbag_settings_lifecycle.py (plugin): settings lifecycle, stale and audit - /learny prep proposes, the retro kitty applies (plan 5c).

  python -X utf8 kitlib/bossy/kitbag.py settings lifecycle | stale | audit ...   # the verbs live in kitbag_settings.py; this part judges the keys
Exit codes: none of its own (kitbag_settings.py cmd_settings).
Sections: L7-14 names · L16-174 lifecycle (plan 5c, owner 2026-12-04 "we cant do 100+ settings each time")
"""
# ---- names: the settings names this part reads (kitbag_settings.py); live_path late, so a patch reaches it
globals().update({n: getattr(plugin('settings'), n) for n in (
    'SECRET', '_CAND', '_num', '_when', 'board_of', 'candidates', 'catalog', 'clock', 'facet_rules', 'judged', 'key_readers', 'last_changes', 'rows',
    'write_atomic')})


def live_path(name, create=False):   # late: a patch of plugin('settings').live_path reaches this part
    return plugin('settings').live_path(name, create)

# ---- lifecycle (plan 5c, owner 2026-12-04 "we cant do 100+ settings each time"): /learny prep proposes, the retro kitty applies
UNIT_WORDS = {'every', 'minutes', 'minute', 'hours', 'days', 'sec', 'seconds', 'ms', 'gb', 'mb', 'max', 'min', 'count'}   # shared units are no kinship


def _words(key):
    return {w.lower() for w in re.findall(r'[A-Z]?[a-z]+|\d+', key.rsplit('.', 1)[-1])} - UNIT_WORDS


def lifecycle_pick(cat, readers, sets, changed, first_at, now, months):
    """{delete, merge, inline, window}: delete = no code reads it; merge = two keys of one group with the same type and
    unit, defaults within 10% (or equal) and 2+ shared name words; inline = read, set in no layer, never changed, not learned, a real
    default, over a full window of the params-changes log (rule-data-driven: months = pool.shrinkWindowMonths; a shorter log: none)."""
    live = [k for k in cat if readers.get(k)]
    out = {'delete': sorted(k for k in cat if k in readers and not readers[k]), 'merge': [], 'inline': [],
           'window': f'{months} month(s) from {first_at.date() if first_at else "no log"}'}
    for i, a in enumerate(sorted(live)):
        ca = cat[a]
        for b in sorted(live)[i + 1:]:
            cb = cat[b]
            if ca['base'] != cb['base'] or ca.get('unit', '') != cb.get('unit', '') or len(_words(a) & _words(b)) < 2:
                continue
            if ca['group'] != cb['group'] or ca.get('learned') or cb.get('learned'):   # a merge loses separate learning
                continue
            da, db = ca.get('default'), cb.get('default')
            near = (da == db) if ca['base'] != 'number' or _num(da) is None or _num(db) is None else abs(_num(da) - _num(db)) <= .1 * max(abs(_num(da)), abs(_num(db)), 1e-9)
            if da is not None and near:
                out['merge'].append([a, b])
    if months > 0 and first_at and first_at <= now - datetime.timedelta(days=30 * months):
        out['inline'] = sorted(k for k in live if not sets.get(k) and k not in changed and not cat[k].get('learned') and cat[k].get('default') not in (None, '', {}, [])
                               and cat[k]['base'] not in ('map', 'list') and not k.startswith('guard.') and cat[k]['origin'] != 'step' and not SECRET.search(k))
    return out


def param_history(ly):
    """(first params-changes 'at' or None, the long window in months: pool.shrinkWindowMonths, default 2) of the live clone."""
    first, f = None, live_path('params-changes')
    if osp.isfile(f):
        with open(f, encoding='utf-8', errors='replace') as fh:
            try:
                first = clock.parse(json.loads(fh.readline()).get('at'))   # a naive 'at': local
            except (ValueError, AttributeError):
                first = None
    months = _num(cfg_at(resolve_config(ly), 'pool.shrinkWindowMonths'))
    return first, 2 if months is None else months


def lifecycle(kit=None, now=None):
    """lifecycle_pick on this kit's catalog, code, layers and the live clone's params-changes log."""
    kit = kit or KIT_DIR
    cat, ly = catalog(kit), config_layers(kit)
    readers = key_readers(kit, [k for k in cat if not judged(cat[k])])
    sets = {k: [n for n, v in ly if cfg_at(v, k) is not None] for k in cat}
    first, months = param_history(ly)
    return lifecycle_pick(cat, readers, sets, set(last_changes()), first, now or datetime.datetime.now(datetime.timezone.utc), months)


# plan P6 (learny prep, pure script): a kit-tuned key collecting, never learned or untouched 30+ days -> one cause; fix: kitty to-do
STALE_CAUSES = {'nosrc': ('no data source', 'wire a source: params.add_obs at the code that measures it'),
                'norun': ('code path never runs', ''),   # a path this machine never takes (no such build): no fix
                'learner': ('learner errors or small sample', 'fix the learner or its sample (bossy.py param show)'),
                'dead': ('dead', 'remove the key: registry, sample and desc rows')}




def stale_pick(cat, pst, last, nosrc, dead, now, days=30, fams=(), rare_days=0, first=None):
    """{cause: [keys]} over learned keys: no person or learner change for days -> nosrc (no obs site, n 0) | norun (no
    observation in days; a rare path, under 5 learned: in rare_days, once the log since first is that long) | learner (a failure,
    under 5 observations or no evaluation in days); dead = no code names it. Hidden: a family variant (fams: one site's prefix)
    with no state while a sibling learns (a stack this machine never builds); a source first read within days (collecting)."""
    old = lambda ts, w=days: not [t for t in ts if t and (now - t).days < w]
    learns = lambda k: sum(int(e.get('n') or 0) for e in (pst.get(k) or {}).values() if isinstance(e, dict))
    out = {c: [] for c in STALE_CAUSES}
    for key in sorted(cat):
        if key in dead:
            out['dead'].append(key)
            continue
        cx = [e for e in (pst.get(key) or {}).values() if isinstance(e, dict)]
        if not cat[key].get('learned') or not old([_when(e.get('changed')) for e in cx] + [_when((last.get(key) or {}).get('at'))]):
            continue
        n = learns(key)
        if key in nosrc and not n:
            out['nosrc'].append(key)
            continue
        fam = next((p for p in fams if key.startswith(p)), '')
        if not cx and fam and any(learns(k) for k in pst if k.startswith(fam) and k != key):
            continue
        w = max(days, rare_days) if n < 5 else days
        obs = [_when(o[0]) for e in cx for o in (e.get('obs') or [])[-1:] if o] + [_when(max(e['hr'])) for e in cx if isinstance(e.get('hr'), dict) and e['hr']]   # hourly sketches: older obs
        if w > days and old(obs) and not (old(obs, w) and first and (now - first).days >= w):
            continue   # a rare path: no reading in days, waiting its long window
        sn = [t for t in (_when(e.get('since')) for e in cx) if t]
        if old(obs, w):
            out['norun'].append(key)
        elif (not sn or (now - min(sn)).days >= days) and (n < 5 or not old([_when(e.get('lastFail')) for e in cx]) or old([_when(e.get('evalAt')) for e in cx])):
            out['learner'].append(key)
    return out


def stale(days=30, now=None):
    """stale_pick on this kit's catalog and code scan and the live clone's param state and change log; None: no param state."""
    p = live_path('param-state')
    if not osp.isfile(p):
        return None
    dead, dup = candidates()
    first, months = param_history(config_layers(KIT_DIR))
    return stale_pick(catalog(), (load_json(p)[0] or {}).get('byKey') or {}, last_changes(),
                      _CAND.get(KIT_DIR + '|nosrc', set()), set(dead) | set(dup), now or datetime.datetime.now(datetime.timezone.utc), days,
                      _CAND.get(KIT_DIR + '|fams', set()), 30 * months, first)


# plan T5 d (learny prep, weekly, pure script): each key's class (revy settings audit 2026-12-10) and its drift -> ledger rows.
# Dead keys and duplicate meanings stay with lifecycle (delete, merge) and stale (dead); this adds what they miss.
AUDIT_DOCS = ('SETUP.md', 'FEATURES.md', 'README.md')   # person docs: a hidden key named there needs `settings explain`
AUDIT_KINDS = {'board': 'kit-tuned key shown on the board: drop its board=shown, or make it person-owned',
               'new': 'new since the last audit: confirm its class (A learn rule, B board hidden, C person)',
               'moved': 'class changed since the last audit: check its board property and the docs naming it',
               'doc': 'a person doc names a kit-tuned key: add "kit-tuned: `kitbag.py settings explain <key>`" on that line',
               'doc-b': 'a person doc names a person key off the dashboard: keep what it sets, add `kitbag.py settings explain <key>`; never "kit-tuned"'}


def audit_pick(cat, boards, readers, docs, prev):
    """(classes, [(kind, key, where)]): class A learned | B board hidden, not learned | C person | D no code reads it (readers[k]
    empty); board = an A key shown; new / moved = a class missing from / unlike prev (no prev: none; D: stale and lifecycle own it);
    doc / doc-b = a hidden A / B key in backticks on a docs line without `settings explain`, one row per key (where: its files:lines)."""
    cls = {k: 'D' if k in readers and not readers[k] else 'A' if c.get('learned') else 'B' if boards[k] == 'hidden' else 'C' for k, c in cat.items()}
    out = [('board', k, '') for k in sorted(cls) if cls[k] == 'A' and boards[k] == 'shown']
    if prev:
        out += [('new', k, cls[k]) if k not in prev else ('moved', k, f'{prev[k]} -> {cls[k]}') for k in sorted(cls) if prev.get(k) != cls[k] and cls[k] != 'D']
    hid, at = {k for k, v in cls.items() if v in ('A', 'B')}, {}
    for f, text in docs.items():
        for ln, line in enumerate(text.split('\n'), 1):
            for k in set(re.findall(r'`([A-Za-z]\w*(?:\.\w+)+)`', line)) & hid if 'settings explain' not in line else ():
                at.setdefault(k, []).append(f'{f}:{ln}')
    return cls, out + [('doc' if cls[k] == 'A' else 'doc-b', k, ','.join(w)) for k, w in sorted(at.items())]


def audit(days=0, dry_run=False, now=None):
    """audit_pick on this kit; days > 0 and the last audit under days old: {'skip', 'found': the last audit's}. Keeps .state
    settings-audit.json (classes, findings, each one's first-seen at = the caller's now, learny prep's t0: a judged ledger row
    stays judged while it recurs; the live clone's, under its lock); dry_run writes nothing."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    f = live_path('settings-audit')
    st = load_json(f)[0] or {}
    last = _when(st.get('at')) if st.get('at') else None
    if days > 0 and last and (now - last).total_seconds() < days * 86400:
        return {'skip': f"last audit {str(st['at'])[:10]}, every {_num(days)} d", 'found': st.get('found') or []}
    cat, fr = catalog(), facet_rules()
    readers = key_readers(KIT_DIR, [k for k in cat if not judged(cat[k])])
    docs = {d: read(osp.join(KIT_DIR, d)) for d in AUDIT_DOCS if osp.isfile(osp.join(KIT_DIR, d))}
    cls, found = audit_pick(cat, {k: board_of(c, fr) for k, c in cat.items()}, readers, docs, st.get('classes') or {})
    t, seen = now.isoformat(), {f"{r.get('kind')}|{r.get('key')}": r.get('at') for r in st.get('found') or [] if isinstance(r, dict)}
    rows = [{'kind': k, 'key': key, 'where': w, 'at': seen.get(f'{k}|{key}', t)} for k, key, w in found]
    if not dry_run:
        with locked(live_path('settings-audit', create=True)):   # merged with an audit saved since our read: the earliest first-seen stays
            old = {f"{r.get('kind')}|{r.get('key')}": r.get('at') for r in (load_json(f)[0] or {}).get('found') or [] if isinstance(r, dict)}
            rows = [dict(r, at=min(r['at'], old.get(f"{r['kind']}|{r['key']}") or r['at'])) for r in rows]
            write_atomic(f, json.dumps({'at': t, 'classes': cls, 'found': rows}))
    return {'at': t, 'counts': {c: sum(v == c for v in cls.values()) for c in 'ABCD'}, 'found': rows}


