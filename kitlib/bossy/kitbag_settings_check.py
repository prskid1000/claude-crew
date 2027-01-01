"""kitbag_settings_check.py (plugin): settings check - layer files and code reads vs the catalog, FEATURES.md and SETUP.md rows, spelling and naming ratchets, the reader of each key.

  python -X utf8 kitlib/bossy/kitbag.py settings check [--json]   # the verb and lint_hook live in kitbag_settings.py; this part finds the problems
Exit codes: none of its own (kitbag_settings.py cmd_settings).
Sections: L9-14 names · L17-146 audit · L149-273 features · L276-346 naming · L349-504 noread
"""
from fnmatch import fnmatchcase

# ---- names: the settings names this part reads (kitbag_settings.py); catalog late, so a patch reaches it
globals().update({n: getattr(plugin('settings'), n) for n in ('EXAMPLE_JSON', 'facet_rules', 'judged', 'map_entry', 'src_of', 'value_problem')})


def catalog(kit=None):   # late: a patch of plugin('settings').catalog reaches this part
    return plugin('settings').catalog(kit)


# ---- audit: settings check (settings audit 2026-12-02): layer files vs known keys, code reads vs known keys, the one layer reader
LAYER_READERS = ('kitlib/_kit/config.py', 'kitlib/crafty/kit_config.py', 'kitlib/bossy/kitbag.py')   # the layer resolvers
LAYER_OPEN = re.compile(r'''(?:osp\.join\(|os\.path\.join\(|\bjoin\()[^\n)]*kit\.local\.json''')   # the file's path built in code
KEY_READS = (re.compile(r'''\b(?:kit_param|kitParam|kitPin)\(\s*(?:\w+,\s*)?['"]([A-Za-z]\w*(?:\.\w+)+)['"]'''),
             re.compile(r'''\b(?:cfg_at|at)\(\s*[\w.()]+,\s*['"]([A-Za-z]\w*(?:\.\w+)+)['"]'''),   # Python readers (audit P2)
             re.compile(r'''(?<!\w)(?:setting|_setting|cfg|step_conf|param|fparam|_p|num|pnum)\(\s*['"]([A-Za-z]\w*(?:\.\w+)+)['"]'''))
ENVY_OPT = re.compile(r'''(?<![\w])(?:config\.)?opt\(\s*['"]([A-Za-z]\w*(?:\.\w+)+)['"]''')   # envy config.opt(k) reads localEnv.<k>


def known_keys(kit=None):
    """(catalog, names): names = catalog keys, kit.example.json sample paths and the configuration.md row names (a parent or a child of one is known too)."""
    kit = kit or KIT_DIR
    cat, ex = catalog(kit), load_json(osp.join(kit, EXAMPLE_JSON))[0] or {}
    names = set(cat) | {p for p in key_paths({k: v for k, v in ex.items() if not k.startswith('_')}) if '._' not in p}
    names |= {n for row in conf_rows(kit) for n in re.split(r',\s*', row) if n and not n.startswith('_')}
    return cat, names


def is_known(key, names):
    """A known key, a section holding known keys, an entry under a known key (a map, a documented section) or a USER_MAPS section."""
    if key in names or any(n.startswith(key + '.') for n in names) or any(key == m or key.startswith(m + '.') for m in USER_MAPS):
        return True
    return any(key.startswith(n + '.') and not any(m.startswith(n + '.') for m in names) for n in names)   # under a leaf (a map, a documented key), not a section


def reader_code(kit):
    """Tracked kit .py / .js (no tests) and the org repo's tracked .py / .js (org skills read org keys): what counts as a settings reader."""
    od = org_dir(kit)
    fs = [(kit, f) for f in tracked(kit) if f.endswith(('.py', '.js')) and not f.startswith('kitlib/tests/')]
    fs += [(od, f) for f in (tracked(od) if osp.isdir(osp.join(od, '.git')) else []) if f.endswith(('.py', '.js'))]
    return '\n'.join(src_of(d, f) for d, f in fs)


def landed_since(kit, key):
    """Main gained a code line naming the key's last word after this branch began: the shared org layer is ahead of an older branch."""
    rc, o, _ = git(kit, 'diff', 'HEAD...origin/main', '--', '*.py', '*.js', ':!kitlib/tests')
    n = lambda sign: len(re.findall(rf'''^{sign}.*['".]{re.escape(key.rsplit('.', 1)[-1])}\b''', o, re.M))
    return rc == 0 and n(r'\+') > n('-')   # an edited line is no gain


def unknown_key(key, kit=None, names=None, code=None):
    """None for a real setting, else its nearest known key ('' = none): not known, and its last word in no tracked code (a read through a section object)."""
    kit = kit or KIT_DIR
    names = names if names is not None else known_keys(kit)[1]
    if is_known(key, names):
        return None
    code = code if code is not None else reader_code(kit)
    return None if re.search(r'''['".]''' + re.escape(key.rsplit('.', 1)[-1]) + r'\b', code) else nearest_key(key, names)


def _dist(a, b, cap=2):
    """Edit distance, cut off above cap."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def nearest_key(key, names):
    """The known key within 2 edits of `key` (same depth), else ''."""
    best = min(((_dist(key, n), n) for n in names if n.count('.') == key.count('.')), default=(9, ''))
    return best[1] if best[0] <= 2 else ''


def code_reads(kit, files=None):
    """{dotted key: first file:line} of every literal settings read in tracked code (tests read made-up keys)."""
    out = {}
    for f in files if files is not None else tracked(kit):
        if not f.endswith(('.py', '.js')) or f.startswith('kitlib/tests/'):
            continue
        for ln, line in enumerate(src_of(kit, f).split('\n'), 1):
            for rx in KEY_READS:
                for key in rx.findall(line):
                    if not key.endswith('.json'):   # a layer file name passed to a reader (local_config(kit, 'kit.local.json')), not a key
                        out.setdefault(key, f'{f}:{ln}')
            for key in ENVY_OPT.findall(line) if f.startswith('kitlib/envy/') else ():
                out.setdefault('localEnv.' + key, f'{f}:{ln}')
    return out


def settings_check(kit=None, files=None):
    """[(code, where, what)]: SET-LAYER a file besides the three resolvers opens kit.local.json to read settings (org / user values
    are lost there; a writer or a path print says `layer-ok: <why>` on the line); SET-MISSPELT a layer file's key within 2 edits of a
    known one, or one no catalog, doc or kit / org code names; SET-UNDECLARED code reads a key no catalog, sample or configuration.md row names (counted against _facets.undeclared); SET-RENAMED
    a layer sets a merged key's old name; SET-VALUE a layer value that is no regex or a percentage over 100; SET-NEEDS a value without its partner (NEEDS); SET-FEATURE FEATURES.md vs the switches; SET-NOREAD a catalog key no code reads (key_readers; a desc line with `judgement: <why>` is exempt)."""
    kit = kit or KIT_DIR
    cat, names = known_keys(kit)
    out = []
    for f in files if files is not None else tracked(kit):
        if f in LAYER_READERS or f.startswith('kitlib/tests/') or not f.endswith(('.py', '.js')):
            continue
        for ln, line in enumerate(src_of(kit, f).split('\n'), 1):
            if LAYER_OPEN.search(line) and 'layer-ok:' not in line:
                out.append(('SET-LAYER', f'{f}:{ln}', 'reads kit.local.json itself: org and user layer values are ignored here -> the merged config '
                            '(_kit.config.setting, kit_config.py kitConfig, kitbag.py resolve_config(config_layers(kit))); a writer: `layer-ok: <why>` on the line'))
    code = reader_code(kit)
    ren = renamed_keys(kit)
    from _kit import steps
    step_alias = steps.renames(kit)
    for layer, vals in config_layers(kit):
        for p in dict.fromkeys([*key_paths({k: v for k, v in vals.items() if not k.startswith('_')}), *(k for k, c in cat.items() if 'also' in c)]):   # a typed key under a map too
            if bad := value_problem(p, cfg_at(vals, p), (cat.get(p) or {}).get('max'), cat.get(p)):   # a hand-edited file passes no `settings set`
                out.append(('SET-VALUE', f'{layer} layer {p}', bad))
            if p in ren and layer != 'org' and cfg_at(vals, ren[p]) is not None:   # both names in a person's layer: migrate keeps both when they differ
                out.append(('SET-RENAMED', f'{layer} layer {p}', f'renamed to {ren[p]}, which this layer also sets: keep the right value under {ren[p]}, then kitbag.py settings unset {p} --level {layer}'))
            elif p in ren and layer != 'org' and p not in step_alias:   # the org layer keeps an old name while teammates' kits read it; a step leaf reads its old name (alias): migrate moves it, no lint stop
                out.append(('SET-RENAMED', f'{layer} layer {p}', f'renamed to {ren[p]}: kitbag.py migrate moves a machine / user value (org: edit org/kit.org.json)'))
            near = None if '._' in p or p in ren or re.search(r'(?:^|\.)\d+(?:\.|$)', (map_entry(p, cat) or ('', ''))[1]) else unknown_key(p, kit, names, code)
            if (near or (near == '' and ('.' not in p or is_known(p.rsplit('.', 1)[0], names)))) and not (layer == 'org' and landed_since(kit, p)):   # '': nothing names or reads it (under an undocumented map read whole: an entry)
                out.append(('SET-MISSPELT', f'{layer} layer {p}', f'not a setting, nearest: {near} -> rename it (kitbag.py settings explain {near})' if near else
                            f'not a setting and no kit or org code reads it -> kitbag.py settings unset {p} --level {layer}, or document its reader'))
    user = lambda k: any(k == m or k.startswith(m + '.') for m in USER_MAPS)   # strict: a catalog key, its section, a map entry
    und = {k: w for k, w in code_reads(kit, files).items() if not (k in cat or user(k) or map_entry(k, cat) or any(c.startswith(k + '.') for c in cat))}
    base = facet_rules(kit).get('undeclared')
    if base is not None and len(und) > int(base):
        out.append(('SET-UNDECLARED', min(und.values()), f'{len(und)} setting(s) read by code outside the catalog (no registry row, no kit.example.json sample; '
                    f'baseline {base}): {", ".join(sorted(und)[:8])}{" ..." if len(und) > 8 else ""} -> a sample or a registry row (kitbag.py settings check lists all)'))
    for key, where in key_readers(kit, [k for k in cat if not judged(cat[k])], files).items():
        if not where:
            out.append(('SET-NOREAD', key, 'no code reads it (prose alone leaves it to an agent): read it in a script, drop it, or say "judgement: <why>" in its settings.desc.json line'))
    out += needs_problems(resolve_config(config_layers(kit)))
    fr = facet_rules(kit)
    out += default_drift(kit, cat, files) + unit_spellings(cat, base=fr.get('unitSpellings'))
    out += legacy_names(kit, files, fr.get('legacyNames')) + dup_helpers(kit, files, fr.get('dupHelpers'))
    out += feature_problems(kit, cat)
    return out, und


# ---- features: FEATURES.md "Switches" holds a row per feature or behaviour switch (owner 2026-12-09: no timings, no learned keys)
FEATURES_MD = 'FEATURES.md'
FEATURE_WORD = re.compile(r'(?:^|\.)(?:type|mode|trigger|store|tool|learning|layout)$|^[a-z]\w*Type$')   # an adapter or mode choice
MODE_DESC = re.compile(r'\((?:mode|on ?/ ?off)\)\s*$')   # a settings.desc.json line tagged as a choice


def is_feature(c):
    """An on/off or modes key, or an adapter / mode choice; never a learned tunable or a number, timing, cap or name."""
    return c['origin'] != 'param' and not c.get('learned') and 'spec' not in c and (c['base'] in ('boolean', 'modes') or (
        c['base'] in ('string', 'any') and bool(FEATURE_WORD.search(c['key']) or MODE_DESC.search(c.get('desc') or ''))))


def md_table(text, section):
    """[{lower header: cell}] of the first table under `## <section>` (setup reads FEATURES.md this way at run time)."""
    part = next((s for s in re.split(r'(?m)^## ', text or '') if s.startswith(section + '\n')), '')
    lines = [x for x in part.split('\n') if x.startswith('|')]
    cells = lambda x: [c.strip() for c in re.split(r'(?<!\\)\|', x.strip())[1:-1]]
    head = [h.lower() for h in cells(lines[0])] if lines else []
    return [dict(zip(head, cells(x))) for x in lines[2:]]


FEATURE_LITERAL = re.compile(r'^(?:[\w.:-]+|\[\]|\{\})$')   # a Values token setup can offer (not "a vendor", "[repos]")


def feature_value(tok):
    """A FEATURES.md value token -> its JSON value: true / false, [] / [a, b], {}, unset = None, else the word."""
    t = str(tok).strip().strip('`').strip()
    if t.startswith('[') and t.endswith(']'):
        return [feature_value(x) for x in t[1:-1].split(',')] if t[1:-1].strip() else []
    return {} if t == '{}' else (t == 'true') if t in ('true', 'false') else None if t == 'unset' else t


def feature_rows(kit=None):
    """FEATURES.md "Switches" rows -> [{keys, key, area, options, default, layer, effect, roles, needs [(key, op, value)], modes {mode: value}}]."""
    out = []
    for r in md_table(read(osp.join(kit or KIT_DIR, FEATURES_MD)), 'Switches'):
        keys = re.findall(r'`([^`]+)`', r.get('key', ''))
        if not keys:
            continue
        toks = [t.strip().strip('`') for t in r.get('values', '').split(' / ')]
        needs = [(m.group(1), m.group(2) or '', feature_value(m.group(3) or '')) for x in r.get('needs', '').split(',')
                 if (m := re.fullmatch(r'\s*`?([\w.]+?)(?:(!=|=)([^`]*))?`?\s*', x)) and x.strip()]
        modes = {m.group(1): feature_value(m.group(2)) for x in r.get('modes', '').split(' · ') if (m := re.fullmatch(r'\s*([\w-]+):\s*`?(.+?)`?\s*', x))}
        out.append({'keys': keys, 'key': keys[0], 'area': r.get('area', ''), 'layer': r.get('layer', ''), 'effect': r.get('effect', ''),
                    'options': [feature_value(t) for t in toks if FEATURE_LITERAL.match(t)], 'default': feature_value(toks[0]) if toks and FEATURE_LITERAL.match(toks[0]) else None,
                    'roles': [x.strip() for x in r.get('roles', '').split(',') if x.strip()], 'needs': needs, 'modes': modes})
    return out


COND = re.compile(r'\s*`?([\w.:-]+)\s*(?:(!=|=)\s*([^`]*?))?`?\s*')   # an Ask if / Skip if atom: mode=x, role=x, <group>=<option>, <key>[!=]<value>


def setup_groups(kit=None):
    """SETUP.md "Setup groups" -> [{name, roles, askIf, skipIf [(lhs, op, value)], question, options [{label, sets {key: value}, implies
    {group: option}, detail}]}]; a row with no Group adds an option to the group above; group `kit`: sets {key: None} (the kit decides)."""
    out = []
    conds = lambda s: [(m.group(1), m.group(2) or '', (m.group(3) or '').strip()) for x in s.split(',') if x.strip() and (m := COND.fullmatch(x))]
    for r in md_table(read(osp.join(kit or KIT_DIR, 'SETUP.md')), 'Setup groups'):
        if r.get('group', '').strip('`'):
            out.append({'name': r['group'].strip('`'), 'roles': [x.strip() for x in r.get('roles', '').split(',') if x.strip()],
                        'askIf': conds(r.get('ask if', '')), 'skipIf': conds(r.get('skip if', '')), 'question': r.get('question', ''), 'options': []})
        if not out:
            continue
        sets = {}
        for x in re.findall(r'`([^`]+)`', r.get('sets', '')):
            k, eq, v = x.partition('=')
            sets[k.strip()] = feature_value(v) if eq else None
        imp = {g.strip(): o.strip() for x in r.get('implies', '').split(',') if '=' in x for g, _, o in [x.strip().strip('`').partition('=')]}
        out[-1]['options'].append({'label': r.get('option', '').strip('`'), 'sets': sets, 'implies': imp, 'detail': r.get('detail', '').strip().strip('`')})
    return out


def group_problems(kit, rows):
    """SET-FEATURE on SETUP.md "Setup groups": a Sets / Detail key with no "Switches" row, an Implies naming no group option, a condition naming
    nothing (mode, role, a group or a key), a group with under 2 options (an AskUserQuestion needs 2-4)."""
    keys, gs = {k for r in rows for k in r['keys']}, setup_groups(kit)
    opts = {g['name']: {o['label'] for o in g['options']} for g in gs}
    bad = []
    for g in gs:
        n = g['name']
        bad += [f'{n}: Sets {k} (no "Switches" row)' for o in g['options'] for k in o['sets'] if k not in keys]
        if n == 'kit':
            continue
        bad += [f'{n}: {len(g["options"])} option(s), 2-4 needed'] if not 2 <= len(g['options']) <= 4 else []
        bad += [f'{n}: Detail {o["detail"]} (no "Switches" row)' for o in g['options'] if o['detail'] and o['detail'] not in keys]
        bad += [f'{n}: Implies {t}={v} (no such group option)' for o in g['options'] for t, v in o['implies'].items() if v not in opts.get(t, ())]
        bad += [f'{n}: condition {lhs} (not mode, role, a group or a key)' for lhs, _, _ in g['askIf'] + g['skipIf']
                if lhs not in ('mode', 'role') and lhs not in opts and lhs not in keys]
    return [('SET-FEATURE', 'SETUP.md "Setup groups"', f'{b} -> fix the row') for b in bad]


def feature_meta(kit=None):
    """FEATURES.md "Setup": {roles {name: uses}, modes {name: means}} (the role and mode questions' options)."""
    text = read(osp.join(kit or KIT_DIR, FEATURES_MD))
    return {t: {x.get(t[:-1], '').strip('`'): x.get('means', x.get('uses', '')) for x in md_table(text, t.title())} for t in ('roles', 'modes')}


def feature_problems(kit, cat):
    """SET-FEATURE: a feature switch with no FEATURES.md "Switches" row, a row naming no setting (`<x>` in a row = any word), or a
    row whose Needs key, role or mode the doc does not define."""
    if not read(osp.join(kit, FEATURES_MD)):   # a kit without the doc (test kits); README links it
        return []
    rows, meta = feature_rows(kit), feature_meta(kit)
    pats = [re.sub(r'<[^>]+>', '*', k) for r in rows for k in r['keys']]
    out = [('SET-FEATURE', k, f'a feature switch with no row in {FEATURES_MD} "Switches" -> add one (key, default, values, layer, effect)')
           for k, c in sorted(cat.items()) if is_feature(c) and not any(fnmatchcase(k, p) for p in pats)]
    out += [('SET-FEATURE', f'{FEATURES_MD} {p}', 'names no setting (renamed or removed) -> fix or drop the row')
            for p in pats if not any(fnmatchcase(k, p) for k in cat)]
    for r in rows:
        bad = [f'needs {k} (no setting)' for k, _, _ in r['needs'] if not (k in cat or any(k == m or k.startswith(m + '.') for m in USER_MAPS)
                                                                          or map_entry(k, cat) or any(c.startswith(k + '.') for c in cat))]   # as SET-UNDECLARED
        bad += [f'role {x} (not in "Roles")' for x in r['roles'] if meta['roles'] and x != 'all' and x not in meta['roles']]
        bad += [f'mode {x} (not in "Modes")' for x in r['modes'] if x not in meta['modes']]
        out += [('SET-FEATURE', f'{FEATURES_MD} {r["key"]}', f'{b} -> fix the row') for b in bad]
    return out + group_problems(kit, rows)


NEEDS = {('steps.dev.tests', 'bdd'): ('steps.dev.spec', 'spec-first')}   # bdd tests come from the spec's Given/When/Then


def needs_problems(cfg):
    """SET-NEEDS: a merged value whose partner key (NEEDS) holds another value."""
    return [('SET-NEEDS', f'{key} {val}', f'needs {k2} {v2}, the layers give {json.dumps(cfg_at(cfg, k2)) if cfg_at(cfg, k2) is not None else "the default"}'
             f' -> kitbag.py settings set {k2} {v2} (or settings mode use bdd)')
            for (key, val), (k2, v2) in NEEDS.items() if cfg_at(cfg, key) == val and cfg_at(cfg, k2) != v2]


# ---- naming: SET-DEFAULT, SET-UNIT, NAME-LEGACY, NAME-DUP-HELPER (naming audit 2026-12-04, owner: "audit all settings + variable names ... to make sure corrections")
FALLBACK_READ = re.compile(r'''\b(?:param|fparam|num|_p|kit_param|pnum|kitParam)\(\s*['"]([A-Za-z]\w*(?:\.\w+)+)['"]\s*(?:,\s*(-?\d+(?:\.\d+)?)\s*\)|\)\)?\s*or\s+(-?\d+(?:\.\d+)?)\b)''')
UNIT_ODD = {'Min': 'Minutes', 'Mins': 'Minutes', 'Seconds': 'Sec', 'Secs': 'Sec', 'Hrs': 'Hours'}   # the kit's spelling: Minutes, Sec, Hours, Days, Ms


def default_drift(kit, cat, files=None):
    """SET-DEFAULT: a code fallback (a param read's second argument, or `or <n>` after it) that differs from the key's registry default
    (`default-ok: <why>` exempts)."""
    out = []
    for f in files if files is not None else tracked(kit):
        if not f.endswith(('.py', '.js')) or (f.startswith('kitlib/tests/') and f != 'kitlib/tests/kit_tests.py'):
            continue
        for ln, line in enumerate(src_of(kit, f).split('\n'), 1):
            for m in FALLBACK_READ.finditer(line):
                key, lit = m.group(1), m.group(2) or m.group(3)
                d = (cat.get(key) or {}).get('default')
                if isinstance(d, (int, float)) and not isinstance(d, bool) and float(lit) not in (float(d), 0.0) and 'default-ok:' not in line:
                    out.append(('SET-DEFAULT', f'{f}:{ln}', f'{key}: code fallback {lit}, registry default {d} -> use the registry default (or `default-ok: <why>`)'))
    return out


def unit_spellings(cat, base=None):
    """SET-UNIT: keys whose last word spells a unit another way than the kit (Min / Seconds / Hrs), over the _facets.unitSpellings baseline."""
    odd = sorted(k for k, c in cat.items() for s in UNIT_ODD if k.rsplit('.', 1)[-1].endswith(s) and len(k.rsplit('.', 1)[-1]) > len(s)
                 and str(c.get('unit') or '') in ('min', 's', 'h', ''))   # a time unit or none given (decide.minMatches: unit count, a minimum)
    if base is None or len(odd) <= int(base):
        return []
    return [('SET-UNIT', odd[0], f'{len(odd)} key(s) spell a unit off the kit form (baseline {base}; Minutes, Sec, Hours, Days, Ms): {", ".join(odd)} -> name a new key with the kit form')]


LEGACY_NAME = re.compile(r'\b[A-Z][a-z]+(?:[A-Z][a-z]+)?-Kit[A-Z]\w*')   # Get-KitParam, ConvertTo-KitLaneText: the retired shell port's names


def _code_files(kit, files):
    return [f for f in (files if files is not None else tracked(kit)) if f.endswith('.py') and not f.startswith('kitlib/tests/')]


def legacy_names(kit, files=None, base=None):
    """NAME-LEGACY: Verb-KitName words in Python (code, strings, docstrings, comments) over the _facets.legacyNames baseline (ratchet down)."""
    hits = [(f, ln) for f in _code_files(kit, files) for ln, line in enumerate(src_of(kit, f).split('\n'), 1) for _ in LEGACY_NAME.finditer(line)]
    if base is None or len(hits) <= int(base):
        return []
    return [('NAME-LEGACY', f'{hits[0][0]}:{hits[0][1]}', f'{len(hits)} shell-port name(s) (Verb-Kit<Name>) in Python, baseline {base} -> say the Python name or the job '
             '(pattern: kitbag_settings_check.py LEGACY_NAME)')]


def dup_helpers(kit, files=None, base=None):
    """NAME-DUP-HELPER: top-level defs (3+ lines) with the same body (docstring aside) in two or more modules, extra copies over
    _facets.dupHelpers: import the one in _kit instead."""
    groups, rows = {}, []
    for f in _code_files(kit, files):
        src = src_of(kit, f)
        try:
            tree = py_tree(src)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.end_lineno - node.lineno >= 2:
                body = node.body[1:] if isinstance(node.body[0], ast.Expr) and isinstance(getattr(node.body[0], 'value', None), ast.Constant) else node.body
                if body:   # the shape first: only equal shapes are dumped whole
                    rows.append((tuple((type(x).__name__, len(py_nodes(x))) for x in body), body, f'{f}:{node.lineno} {node.name}'))
    shapes = Counter(s for s, _, _ in rows)
    for s, body, where in rows:
        if shapes[s] > 1:
            groups.setdefault(ast.dump(ast.Module(body=body, type_ignores=[])), []).append(where)
    dup = [g for g in groups.values() if len({x.split(':')[0] for x in g}) > 1]
    extra = sum(len(g) - 1 for g in dup)
    if base is None or extra <= int(base):
        return []
    return [('NAME-DUP-HELPER', dup[0][0].split(' ')[0], f'{extra} copied helper(s), baseline {base}: ' + '; '.join(' = '.join(g) for g in dup[:4])
             + (' ...' if len(dup) > 4 else '') + ' -> keep one (a _kit module), import it')]


# ---- noread: SET-NOREAD (settings audit 2026-12-04, owner: every setting "used in code ... deterministic, not orphaned or given to agent to think")
NOREAD_SKIP = ('kitlib/bossy/kitbag_settings.py', 'kitlib/bossy/kitbag_settings_check.py', 'kitlib/bossy/lib/settings_edit.py')   # list and edit every key: no reader


def _code_text(f, t):
    """Code without comments; workflow template literals (agent prompts) blanked, line count kept."""
    if f.endswith('.js'):
        return _js_blank(t)
    return '\n'.join(code_line(l, '#') for l in t.split('\n'))


def _js_blank(t):
    """JS with comments and template-literal text blanked (${...} code kept); quoted strings kept (a key passed to a reader)."""
    out, i, n, st = list(t), 0, len(t), ['c']   # c code, t template text, e<depth> template expression
    while i < n:
        ch, top = t[i], st[-1]
        if top == 't':
            if ch == '\\':
                out[i] = ' '
                if i + 1 < n and t[i + 1] != '\n':
                    out[i + 1] = ' '
                i += 2
                continue
            if ch == '`':
                st.pop()
            elif t.startswith('${', i):
                st.append(0)
                i += 2
                continue
            elif ch != '\n':
                out[i] = ' '
            i += 1
            continue
        if ch in '\'"':
            j = i + 1
            while j < n and t[j] not in (ch, '\n'):
                j += 2 if t[j] == '\\' else 1
            i = j + 1
        elif t.startswith('//', i):
            j = t.find('\n', i)
            j = n if j < 0 else j
            out[i:j] = ' ' * (j - i)
            i = j
        elif t.startswith('/*', i):
            j = t.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out[i:j] = [c if c == '\n' else ' ' for c in t[i:j]]
            i = j
        elif ch == '/' and re.search(r'(?:^|[(,=:\[!&|?{};+\-*%<>~^]|\breturn)\s*$', t[max(0, i - 40):i]):   # a regex literal: skipped whole
            j, cls = i + 1, False
            while j < n and t[j] != '\n' and (cls or t[j] != '/'):
                cls = (cls or t[j] == '[') and t[j] != ']'
                j += 2 if t[j] == '\\' else 1
            i = j + 1
        else:
            if ch == '`':
                st.append('t')
            elif isinstance(top, int) and ch == '{':
                st[-1] += 1
            elif isinstance(top, int) and ch == '}':
                st[-1] -= 1
                if st[-1] < 0:
                    st.pop()
            i += 1
    return ''.join(out)


def _build_reader_index(texts):
    """Build single-pass O(1) lookup tables over source files for `key_readers`."""
    word_rx = re.compile(r'[A-Za-z_][\w-]*')
    dyn_rx = re.compile(r'[\w.-]+\.(?:\$|\{|[\'"`]\s*\+)')
    weak_rx = re.compile(r'''(?<![=!]=)(?<![=!]= )['"`]([A-Za-z_][\w-]*)['"`](?!\s*:)|[.$]([A-Za-z_][\w-]*)(?![\w-])''')
    brk_rx = re.compile(r'''['"`]([A-Za-z_][\w-]*)['"`]\s*\]\s*\[\s*['"`]([A-Za-z_][\w-]*)['"`]''')
    get_rx = re.compile(r'''get\(\s*['"]([A-Za-z_][\w-]*)['"]''')
    idx = {}
    for f, t in texts.items():
        wf = set(word_rx.findall(t))
        dyn = '\n'.join(dyn_rx.findall(t)) if ('.' in t and ('$' in t or '{' in t or '+' in t)) else ''
        weak = {}
        for m in weak_rx.finditer(t):
            w = m.group(1) or m.group(2)
            if w not in weak:
                weak[w] = m.start()
        brks = {(m.group(1), m.group(2)) for m in brk_rx.finditer(t)} if ']' in t else set()
        gets = set(get_rx.findall(t)) if 'get(' in t else set()
        idx[f] = (wf, dyn, weak, '$' in t or '{' in t, gets, brks)
    return word_rx, idx


def key_readers(kit, keys, files=None):
    """{key: first 'file:line' that reads it, or ''}: the full key quoted, a built family (prefix.$x, prefix.{x}, 'prefix.' +), its last
    two words as a member chain or index pair, or its last word quoted (no dict key, no compare) / a member in a file that names
    its first word. Test files are no readers; a runner under kitlib/tests/ (kit_tests.py) is."""
    texts = {}
    for f in files if files is not None else tracked(kit):
        test = f.startswith('kitlib/tests/') and re.match(r'(test_\w+|conftest|helpers)\.py$', osp.basename(f))
        if f.endswith(('.py', '.js')) and not test and f not in NOREAD_SKIP:
            texts[f] = _code_text(f, src_of(kit, f))
    word_rx, idx = _build_reader_index(texts)
    q, out = r'''['"`]''', {}
    for key in keys:
        s, hit = key.split('.'), ''
        last = s[-1]
        dot_last = f'.{last}'
        is_w = bool(word_rx.fullmatch(last))
        pref_dot = key.rsplit('.', 1)[0] + '.' if len(s) > 1 else ''
        w0_ok, w2_ok = not word_rx.fullmatch(s[0]), len(s) > 1 and not word_rx.fullmatch(s[-2])
        all_words = is_w and not w0_ok and not w2_ok
        strong_fb = weak_fb = None
        for f, t in texts.items():
            wf, dyn, weak, has_tpl, gets, brks = idx[f]
            has_last = not is_w or last in wf
            if len(s) == 1:
                if not has_last:
                    continue
                can_strong = (not is_w) or (key in t)
            else:
                has_pair = has_last and (w2_ok or s[-2] in wf or w0_ok or s[0] in wf)
                if not has_pair and (not dyn or pref_dot not in dyn):
                    continue
                a0 = s[-2]
                can_strong = (not all_words) or (key in t) or (dyn and pref_dot in dyn) or (
                    has_last and ((a0 in wf and ((dot_last in t) or (a0 in gets and last in gets) or ((a0, last) in brks)))
                                  or (len(s) > 2 and s[0] in wf and has_tpl and dot_last in t)))
            pos = None
            if can_strong:
                if strong_fb is None:
                    rx = [q + re.escape(key) + r'''['"`.]''']
                    if len(s) > 1:
                        a, b = re.escape(s[-2]), re.escape(last)
                        rx += [re.escape(pref_dot) + r'''(?:\$|\{|['"`]\s*\+)''', r'(?<![\w-])' + a + r'\??\.' + b + r'(?![\w-])',
                               q + a + q + r'\s*\]\s*\[\s*' + q + b + q, r'''get\(\s*['"]''' + a + r'''['"].*get\(\s*['"]''' + b + "['\"]"]
                        rx += [q + r'\.'.join(re.escape(x) if j != i else r'(?:\{[^}\n]*\}|\$\(?[\w.]+\)?)' for j, x in enumerate(s)) + q for i in range(1, len(s) - 1)]
                    strong_fb = re.compile('|'.join(rx))
                m = strong_fb.search(t)
                if m:
                    pos = m.start()
            if pos is None and has_last and (w0_ok or s[0] in wf) and (len(s) < 3 or w2_ok or s[-2] in wf):
                if is_w:
                    pos = weak.get(last)
                else:
                    if weak_fb is None:
                        weak_fb = re.compile(r'(?<![=!]=)(?<![=!]= )' + q + re.escape(last) + q + r'(?!\s*:)|[.$]' + re.escape(last) + r'(?![\w-])')
                    m = weak_fb.search(t)
                    pos = m.start() if m else None
            if pos is not None:
                hit = f'{f}:{t.count(chr(10), 0, pos) + 1}'
                break
        out[key] = hit
    return out


def renamed_keys(kit=None):
    """{old key: new key} (params.registry.json _renamed + step leaf aliases, _kit.steps.renames): a merged setting's old name; migrate moves its layer values."""
    from _kit import steps
    return {**steps.renames(kit or KIT_DIR), **((load_json(osp.join(kit or KIT_DIR, PARAMS_JSON))[0] or {}).get('_renamed') or {})}
