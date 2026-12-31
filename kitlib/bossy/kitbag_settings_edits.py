"""kitbag_settings_edits.py (plugin): the dashboard's settings edits - the page's HMAC edit token, the signed POST kitbag_serve.py hands to apply_post, the Settings data (settings dash).

  python -X utf8 kitlib/bossy/kitbag.py settings dash --json   # the verb lives in kitbag_settings.py; this part builds its payload
Exit codes: none of its own (kitbag_settings.py cmd_settings).
Sections: L7-13 names · L15-179 edits
"""
# ---- names: the settings names this part reads (kitbag_settings.py); live_path late, so a patch reaches it
globals().update({n: getattr(plugin('settings'), n) for n in (
    'LAYER_WORDS', 'SECRET', '_at', '_base', 'changed_since', 'last_changes', 'org_ready', 'person_changed', 'rows', 'set_setting', 'write_atomic')})


def live_path(name, create=False):   # late: a patch of plugin('settings').live_path reaches this part
    return plugin('settings').live_path(name, create)

# ---- edits: the dashboard edits; the page embeds an HMAC token; a save POSTs a signed doc to the local server
def _edit_secret():
    """The per-machine signing key (.state, never in a page); made on first use."""
    s = str(_edits_state().get('key') or '')
    if len(s) < 64:
        import secrets
        s = _save_edits_state({}, {}, secrets.token_hex(32))   # a key another process saved first wins: its pages stay valid
    return s


def _hmac(key, msg):
    import hashlib, hmac
    return hmac.new(key.encode('utf-8'), msg.encode('utf-8'), hashlib.sha256).hexdigest()


def edit_token(build, exp):
    """The page's token: HMAC(machine key, build|exp); a Save carries build, exp, tok and sig = HMAC(tok, body)."""
    return _hmac(_edit_secret(), f'{build}|{exp}')


def _edits_state():
    p = live_path('settings-edits')
    return (load_json(p)[0] or {}) if osp.isfile(p) else {}


def check_edit_file(doc, now=None, seen=()):
    """'' when a parsed edits file is signed by this machine (sig covers id and body), unexpired and new, else why not."""
    import hmac
    now = now or time.time()
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k), str) for k in ('id', 'build', 'tok', 'body', 'sig')) \
            or not isinstance(doc.get('exp'), int) or isinstance(doc.get('exp'), bool):
        return 'not a settings edits file (id, build, exp, tok, body, sig)'
    if not hmac.compare_digest(doc['tok'], edit_token(doc['build'], doc['exp'])):
        return 'unsigned: its token is not this machine\'s'
    if not hmac.compare_digest(doc['sig'], _hmac(doc['tok'], f'{doc["id"]}|{doc["body"]}')):
        return 'tampered: its id or body does not match its signature'
    if doc['exp'] < now:
        return 'stale: its page token expired'
    if doc['id'] in seen:
        return 'replayed: this file id was applied already'
    return ''


def _edit_bad(e):
    """'' when one edit has the shape set_setting takes: a key, a value (none for a reset), a plain kind / repo name."""
    if not isinstance(e, dict) or not isinstance(e.get('key'), str) or not isinstance(e.get('reset', False), bool):
        return 'not {key, value | reset: true}'
    if not e.get('reset') and e.get('value') is None:
        return f'{e["key"]}: no value (a reset says reset: true)'
    for f in ('kind', 'repo', 'level'):
        if e.get(f) is not None and not (isinstance(e[f], str) and re.match(r'^[\w-]*$', e[f])):
            return f'{e["key"]}: {f} {json.dumps(e[f])[:40]} is not a plain name'
    if 'layer' in e:   # a page built before the level rename: never saved to the default file unasked
        return f'{e["key"]}: layer is now level: reload the dashboard page'
    return ''


def _spent(st, now=None):
    """The state's spent ids {id: its page token's expiry}, expired ones dropped (an old list: kept a full token life)."""
    now = now or time.time()
    ids = st.get('ids')
    ids = ids if isinstance(ids, dict) else dict.fromkeys(ids if isinstance(ids, list) else [], now + 86400)
    return {i: e for i, e in ids.items() if isinstance(e, (int, float)) and e >= now}


def _save_edits_state(keys, seen, key=None):
    """Merge keys and seen ({id: exp}) into the state under its lock; -> the signing key kept (one already saved wins over key)."""
    key, p = key or _edit_secret(), live_path('settings-edits', create=True)
    with locked(p):   # merged with what another process (server / sweep) saved since our read: no spent id is lost
        cur = _edits_state()
        key = str(cur.get('key') or '') if len(str(cur.get('key') or '')) >= 64 else key
        write_atomic(p, json.dumps({'key': key, 'keys': {**(cur.get('keys') or {}), **keys}, 'ids': _spent({'ids': {**_spent(cur), **seen}})}, ensure_ascii=False))
    return key


def check_edits_doc(doc, now=None, seen=()):
    """(why not, edits) for one signed edits doc (the server's POST body): '' and its edit list when it may apply."""
    bad, edits = check_edit_file(doc, now, seen), []
    try:
        edits = json.loads(doc['body']) if isinstance(doc, dict) and isinstance(doc.get('body'), str) else []
    except ValueError:
        bad = bad or 'body: not JSON'
    if not isinstance(edits, list):
        edits, bad = [], bad or 'body: not a list of edits'
    return bad or next((b for b in map(_edit_bad, edits) if b), ''), edits


def apply_doc_edits(doc, edits, keys, seen):
    """Every edit of a checked doc through set_setting (via ui = the owner's click), a status per key; the id spent.
    -> [(level, line)]; keys and seen ({id: exp}) are updated (the caller saves them)."""
    seen[doc['id']] = doc['exp']
    out = []
    for e in edits:
        try:
            rc, msg, _ = set_setting(e['key'], e.get('value'), e.get('kind') or None, e.get('repo') or None, e.get('level') or None, '',
                                     str(e.get('why') or 'dashboard edit'), 'ui', e.get('reset') is True)
        except Exception as x:   # one broken layer file never blocks the rest
            rc, msg = 1, f'{e["key"]}: {type(x).__name__}: {x}'[:300]
        m = re.search(r'; (\w+ \([^)]*\) still sets it and wins.*|committed in the org repo, push failed.*)$', msg, re.S) if rc == 0 else None   # saved, but it does not hold everywhere
        keys[e['key']] = {'status': 'applied' if rc == 0 else 'refused', 'at': kit_stamp(), 'why': '' if rc == 0 else msg, 'id': doc['id'], **({'warn': m[1]} if m else {})}
        out.append(('INFO' if rc == 0 and not m else 'WATCH', f'settings edit {"applied" if rc == 0 else "refused"}: {msg}'))
    return out


def apply_post(doc, now=None):
    """The server's POST /api/settings: one signed doc applied at once. -> (http code, reply)."""
    st = _edits_state()
    keys, seen = st.get('keys') or {}, _spent(st, now)
    bad, edits = check_edits_doc(doc, now, seen)
    if bad:
        return 403 if bad.startswith(('unsigned', 'tampered', 'stale', 'replayed')) else 400, {'error': bad}
    lines = apply_doc_edits(doc, edits, keys, seen)
    _save_edits_state(keys, seen)
    return 200, {'results': [{'key': e['key'], **keys[e['key']]} for e in edits], 'lines': [f'{lv} {ln}' for lv, ln in lines]}


def dash_payload(now=None):
    """The dashboard's Settings data: compact rows (facets, control, layer, lock reason, param rule), the page token, edit statuses."""
    import secrets
    now = int(now or time.time())
    build, exp = f'{kit_stamp("file")}-{secrets.token_hex(3)}', now + 86400   # no ISO stamp: a JSON reader would re-format a date
    ly, last = config_layers(KIT_DIR), last_changes()
    rs = []
    for r in rows():   # with the code scan: the unused chip and collecting (no param_obs site) as settings facets counts them
        row = {'k': r['key'], 'v': r['value'], 'd': r['default'], **{k: v for k, v in (
            ('ly', r['layer']), ('lys', r['layers']), ('c', r['class']), ('a', r['audience']), ('kd', r['kind']), ('s', r['state']), ('ct', r['control']),
            ('b', r['base']), ('m', r['modes']), ('mn', r['min']), ('mx', r['max']), ('u', r['unit']), ('lk', r['locked']), ('t', r['target']),
            ('doc', (r['doc'] or '')[:200]), ('ds', r['desc']), ('lr', r['learn']), ('rule', None if str(r['learn']).startswith('Fixed') else 1), ('lt', (r['last'] or {}).get('at')), ('bh', 1 if r['board'] == 'hidden' else None)) if v not in (None, '', [])}}
        rs.append(row)
        if r['base'] == 'map' and not r['secret']:   # owner 2026-12-02: a map = a header row (its entry count) + one editable row per entry
            ents = map_rows(row, ly, last, r['desc_entry'])
            row['n'] = len(ents)
            rs += ents
    return {'build': build, 'exp': exp, 'tok': edit_token(build, exp), 'org': org_ready(),
            'edits': _edits_state().get('keys') or {}, 'rows': rs, 'mode': plugin('modes').active_mode()}


def map_rows(row, ly, last=None, desc_entry=''):
    """A map row's entries as rows: key <map>.<entry> (settings set writes it; a learned param reads it as that scope's pin), the
    value through the layers, its default entry, the layer that sets it, a control for its type; the map's facets and lock."""
    key = row['k']
    last = last if last is not None else last_changes()
    week, out, org_locks = changed_since(7, last), [], dict(ly).get('org', {}).get('_locks') or {}

    def walk(path, d, v):   # a nested map (budget.defaults.<tool>.tokens): one row per leaf
        d, v = d if isinstance(d, dict) else {}, v if isinstance(v, dict) else {}
        for e in dict.fromkeys([x for x in list(d) + list(v) if not str(x).startswith('_')]):
            val, de, p = v.get(e, d.get(e)), d.get(e), path + [str(e)]
            if isinstance(val, dict) and val and '.' not in str(e):
                walk(p, de, val)
                continue
            sets = [n for n, c in ly if _at(cfg_at(c, key), p) is not None]
            b = _base(val if val is not None else de)
            ct = {'number': 'number', 'boolean': 'toggle', 'string': 'text'}.get(b) or \
                ('chips' if b == 'list' and not any(isinstance(x, (dict, list)) for x in val or []) else 'json')
            k = f'{key}.{".".join(p)}'
            lk = row.get('lk') or (org_locks.get(k) and f'locked by the org ({org_locks[k]})') or ('its name has a dot: edit the map in the layer file' if any('.' in x for x in p) else '')
            if SECRET.search(k):   # a secret entry: never shown
                val, de, lk = ('(set)' if val not in (None, '') else ''), None, 'a secret: never shown or written here'
            st = [s for s in row.get('s') or [] if s not in ('changed', 'week')] + (['changed'] if sets and person_changed(sets[-1], last.get(k)) else []) + (['week'] if k in week else [])
            out.append({'k': k, 'p': key, 'e': ' · '.join(p), 'v': val, 'd': de, 'b': b, 'ct': ct, 'ly': sets[-1] if sets else 'default', 'lys': sets or ['default'],
                        **{x: row[x] for x in ('c', 'a', 'kd', 't', 'ds', 'u') if x in row}, **{x: y for x, y in (('ds', desc_entry.replace('{entry}', ' · '.join(p))), ('lr', row.get('lr') if str(row.get('lr')).startswith('Learned')
                                                 else f'Fixed: set by hand (not learned); now from {LAYER_WORDS[sets[-1] if sets else "default"]}'), ('s', st), ('lk', lk), ('lt', (last.get(k) or {}).get('at'))) if y}})
    walk([], row.get('d'), row.get('v'))
    return out


