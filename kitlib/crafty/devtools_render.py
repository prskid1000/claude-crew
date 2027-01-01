# devtools_render.py: devtools.py's renderers (MR title and body, commit, reports, wave briefs, test cases) and its spec docs.
# Usage: devtools.py runs it in its own namespace (_part('render')): devtools' names are its names; never imported or run alone.
# Its verbs stay in devtools.py: cases, render, spec. Exit codes: none (devtools.py's).
# Sections: L6-592 render · L595-1142 spec

# ---- render: agent-written artefacts from small specs (one renderer per kind; agents never write the Markdown)
# lists merged by key on update; any other key replaces
SPEC_KEYS = {'checks': 'id', 'qualities': 'id', 'unchanged': 'id', 'cases': 'id', 'rounds': 'round', 'switches': 'setting',
             'outOfScope': 'item', 'changes': 'text', 'risks': 'text', 'mrs': 'url', 'checksRun': 'name', 'specRules': 'id'}
CASE_TYPES = ('positive', 'negative', 'edge', 'regression', 'repro')


def merge_spec(old, new, keys=None):
    """new into old: SPEC_KEYS (or keys) lists by key (an entry's fields merged); cases objects (impact, plan) per field; other keys replaced; None deletes."""
    out = dict(old or {})
    for k, v in (new or {}).items():
        key = (keys or SPEC_KEYS).get(k)
        if v is None:
            out.pop(k, None)
        elif key and isinstance(v, list):
            by = {str(e.get(key)): dict(e) for e in out.get(k) or [] if isinstance(e, dict)}
            for e in v:
                if not isinstance(e, dict) or e.get(key) in (None, ''):
                    raise SystemExit(f'spec {k}: each entry is an object with {key!r}: {str(e)[:80]}')
                if e.get('_del'):   # {"<key>": ..., "_del": true} removes that entry
                    by.pop(str(e[key]), None)
                    continue
                by[str(e[key])] = {**by.get(str(e[key]), {}), **e}
            out[k] = list(by.values())
        elif keys is None and isinstance(v, dict) and isinstance(out.get(k), dict):   # a cases spec's impact: per field
            out[k] = {f: x for f, x in {**out[k], **v}.items() if x is not None}
        else:
            out[k] = v
    return out


def _cell(v):
    """A table cell: one line, pipes escaped."""
    return re.sub(r'\s*\n\s*', ' ', ' · '.join(map(str, v)) if isinstance(v, list) else str(v if v is not None else '')).replace('|', '\\|').strip()


def _table(head, rows):
    return '\n'.join(['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)] + ['| ' + ' | '.join(_cell(c) for c in r) + ' |' for r in rows])


EV_TYPES = {'png': 'screenshot', 'jpg': 'screenshot', 'jpeg': 'screenshot', 'gif': 'screenshot', 'webp': 'screenshot', 'json': 'json', 'har': 'har',
            'log': 'log', 'txt': 'log', 'out': 'log', 'mp4': 'video', 'webm': 'video', 'mov': 'video', 'html': 'page', 'pdf': 'pdf', 'csv': 'csv',
            'xml': 'xml', 'sql': 'sql', 'md': 'notes'}


def _ev_type(name):
    """The link text for an evidence file: its type (json, screenshot, log, video ...), never a URL segment such as 'view'."""
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    return EV_TYPES.get(ext, ext if 1 < len(ext) <= 5 and ext.isalnum() else 'file')


def _ev(cid, ev):
    """Evidence: an image URL inline, another URL as a link named by its type; '<file>=<url>' (devtools.py evidence prints
    the names) types a host link without one (a Drive /view link); text as is."""
    def one(e):
        named = re.match(r'([\w.\-]+)=(https?://\S+)$', e)
        name, url = (named[1], named[2]) if named else ('', e)
        if not re.match(r'https?://\S+$', url):
            return e
        if not named and re.match(r'https?://\S+\.(png|jpe?g|gif|webp)(\?\S*)?$', url, re.I):
            return f'![{cid}]({url})'
        return f'[{_ev_type(name or re.sub(r"[?#].*", "", url).rstrip("/").rsplit("/", 1)[-1])}]({url})'
    return ' · '.join(one(e) for e in (str(x).strip() for x in (ev if isinstance(ev, list) else [ev] if ev else [])))


def case_result(x):
    """A case's Result; a case with "waiver": "<decision id>" that did not run: NOT_TESTED_LOCAL naming it (a person checks it on staging)."""
    r = str(x.get('result') or '')
    return f'NOT_TESTED_LOCAL: waived by {x["waiver"]}: a person checks it on staging' if x.get('waiver') and not r.upper().startswith(('PASS', 'FAIL')) else r


def _verdict(results):
    rs = [str(r).upper() for r in results if r]
    nt = [r for r in rs if r.startswith('NOT_TESTED')]   # PASS + NOT_TESTED_LOCAL: the goal is not tested there (blank read as a gap in review)
    return 'FAIL' if any(r.startswith('FAIL') for r in rs) else '' if not rs or len(rs) < len(results) else 'PASS' if not nt and all(r.startswith('PASS') for r in rs)         else max(set(nt), key=nt.count) if nt and all(r.startswith(('PASS', 'NOT_TESTED')) for r in rs) else ''


SID_REF = re.compile(r'^(?:[\w.-]+:)?S\d+$')   # a spec rule id a check, case, MR or QA result cites


def _as_list(v):
    return [x for x in (v if isinstance(v, list) else re.split(r'[\s,]+', str(v)) if v else []) if str(x).strip()]


def _sids(x):
    """' [S1, S2]': the spec rules a check or case proves (its 'spec' field), cited in every rendered doc."""
    return f' [{", ".join(map(str, _as_list(x.get("spec"))))}]' if _as_list(x.get('spec')) else ''


def render_cases(c, kind, tid=''):
    """The goals file, AI doc or human doc (formats/cases-<kind>.json) from one cases spec."""
    return plugin('docs').render(f'cases-{kind}', cases_data(c, kind, tid))


def doc_path(name, ext='.md', create=True):
    """work/docs/<name><ext>, its folder made when create; each run of characters outside letters, digits, _ . - becomes one _."""
    return os.path.join(kit_path('docs', create=create), re.sub(r'[^\w.-]+', '_', name) + ext)


def cases_file(tid, kind):
    """<task>'s cases spec rendered to work/docs/<task>-<kind>.md -> its path (refused on spec gaps)."""
    c = (state_read(task_file(tid)) or {}).get('cases')
    if not c:
        raise SystemExit(f'task {tid} has no cases spec: devtools.py cases add {tid} <spec.json> first')
    if gaps := cases_gaps(c):
        raise SystemExit(f'cases spec of {tid}: ' + '; '.join(gaps))
    txt = render_cases(c, kind, tid)
    out = doc_path(f'{tid}-{kind}')
    with open(out, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(txt)
    return out


def cases_fill_checks(c):
    """finish: a NOT_TESTED_LOCAL case no human check carries gets one from its steps + expected (the deployed run tests it). -> [notes]"""
    ids, notes = {str(h.get('id')) for key in ('checks', 'qualities', 'unchanged') for h in c.get(key) or [] if isinstance(h, dict)}, []
    for k in c.get('cases') or []:
        if isinstance(k, dict) and case_result(k).upper().startswith('NOT_TESTED') and str(k.get('check') or '') not in ids:
            n = len(ids) + 1
            while f'T{n}' in ids:
                n += 1
            ids.add(f'T{n}')
            api = not k.get('steps') or API_WORDS.search(f'{k.get("steps")} {k.get("expected", "")}')   # the UI-only gate: no endpoint in a human check
            c.setdefault('checks', []).append({'id': f'T{n}', 'area': k.get('area') or '', **({'steps': f'where case {k.get("id")} shows its effect', 'expected': f'as case {k.get("id")} expects',
                                              'noUi': f'no UI trigger: case {k.get("id")}'} if api else {'steps': k['steps'], 'expected': k.get('expected') or ''}),
                                              **({'by': me_agent()} if me_agent() else {})})
            k['check'] = f'T{n}'
            notes.append(f'{k.get("id")} -> T{n}')
    return notes


def me_agent():
    from _kit.os_ import agent_id
    return agent_id()


def own_spec(old, new, replace=False):
    """cases add on a shared task: entries tagged by the caller; another agent's id refused, its title / change kept."""
    me, by, _ = me_agent(), old.get('by'), new.pop('by', None)
    owners = sorted(({str(by)} if by else set()) | {str(e['by']) for k in SPEC_KEYS for e in old.get(k) or [] if isinstance(e, dict) and e.get('by')})
    if not me and owners:   # an unnamed caller would overwrite agents' rows (retro 2026-11-18)
        raise SystemExit(f'cases add: this spec holds rows of {", ".join(owners)}: set CLAUDE_AGENT=<your board join RUN-ID> (or -Agent <it>) and add again. Nothing was written.')
    for k in ('cases', 'checks', 'qualities', 'unchanged') if me else ():
        es = [e for e in new.get(k) or [] if isinstance(e, dict)]
        theirs = {str(e.get('id')): e['by'] for e in old.get(k) or [] if isinstance(e, dict) and e.get('by') not in (None, me)}
        gone = {i: a for i, a in theirs.items() if not owner_active(a) and i in {str(e.get('id')) for e in es}} if replace else {}
        theirs = {i: a for i, a in theirs.items() if i not in gone}   # a gone agent's rows: the fixer's (retro tidy-3)
        if clash := [f'{e["id"]} ({theirs[str(e["id"])]})' for e in es if str(e.get('id')) in theirs]:
            raise SystemExit(f'cases add: {k} id(s) {", ".join(clash)} belong to another agent: use your own ids ({me}-<id>) (owner gone: '
                             f'--replace, logged). Nothing was written.')
        if gone:
            print(f'cases add: {k} {sorted(gone)} taken over by {me}', file=sys.stderr)
            kitlog('calls', 'cases-takeover', {'by': me, 'rows': gone})
        for e in es:
            e.setdefault('by', me)
    if me and not by:
        new['by'] = me   # the first adder owns the top-level fields
    elif me and by != me:   # title / change: first wins, --replace too (tidy-27); other fields merged per item ('<old>; <agent>: <new>')
        for k in [k for k in new if k not in SPEC_KEYS and old.get(k) not in (None, '', new[k])]:
            o, v = old[k], new[k]
            if k not in ('title', 'change') and isinstance(o, dict) == isinstance(v, dict) and isinstance(o, list) == isinstance(v, list):
                new[k] = _merge_val(o, v, me)
            else:
                print(f'cases add: {k} kept ({str(o)[:60]!r}, set by {by}: the first adder owns it, --replace included)', file=sys.stderr)
                new.pop(k)


def _merge_val(o, v, me):
    """One shared-spec scalar: the second agent's value appended once ('<old>; <agent>: <new>')."""
    if isinstance(o, dict) and isinstance(v, dict):
        return {**o, **{k: _merge_val(o.get(k), x, me) for k, x in v.items()}}
    if isinstance(o, list) and isinstance(v, list):
        return o + [e for e in v if e not in o]
    if o in (None, ''):
        return v
    if v in (None, '') or str(v) == str(o) or isinstance(o, (dict, list)) or isinstance(v, (dict, list)):   # a type clash: first wins
        return o
    return o if f'{o}'.endswith(f'; {me}: {v}') or f'; {me}: {v}; ' in f'{o}; ' else f'{o}; {me}: {v}'


USAGE_EXAMPLES = {'evidence': 'python -X utf8 devtools.py evidence "T1 local run" shots/t1-list.png api/t1-get.json --key T1:evidence',
                  'doc': 'python -X utf8 devtools.py doc "T1 testing doc (AI)" ai-t1.md --key T1:testing-ai'}


def cases_clear(tid, rest):
    """A stale field off a case or (-) the task state, logged in "cleared"; --undo restores it (no hand edits, 2026-12-03)."""
    fld, undo = (rest[rest.index('--field') + 1:] or [''])[0] if '--field' in rest else '', '--undo' in rest
    rid = (rest or [''])[0]
    if rid.startswith('--') or fld in ('', 'id', 'cases', 'cleared'):
        raise SystemExit('cases clear <task> <case id|-> --field <name> [--undo]')

    def change(x):
        al = [e for k in ('cases', 'checks', 'qualities', 'unchanged') for e in (x.get('cases') or {}).get(k) or [] if isinstance(e, dict)]
        row, log = x if rid == '-' else next((e for e in al if str(e.get('id')) == rid), None), x.setdefault('cleared', [])
        last = next((e for e in reversed(log) if (e.get('id'), e.get('field')) == (rid, fld)), None)
        if row is None:
            raise SystemExit(f'cases clear: {tid} has no case {rid}; its ids: {", ".join(str(e.get("id")) for e in al)}')
        if not (last if undo else fld in row):
            raise SystemExit(f'cases clear: {tid} {rid} has no {"cleared " * undo}field {fld}')
        if undo and row.get(fld, last['value']) != last['value']:
            raise SystemExit(f'cases clear: {tid} {rid} has a newer {fld}; clear it first, then --undo')
        if undo:
            log.remove(last); row[fld] = last['value']
        else:
            log.append({'id': rid, 'field': fld, 'value': row.pop(fld), 'at': kit_stamp(), 'by': me_agent()})
    task_index(tid, change)
    print(f'cases {tid} {rid}: {fld} ' + ('restored' if undo else 'cleared (--undo restores)'))
    return 0


def cases_drop(tid, ids):
    """Copied or stale rows (cases, checks, qualities, unchanged) off the spec, so goals file, AI and human doc render without them; logged in "cleared"."""
    if not ids or any(i.startswith('--') for i in ids):
        raise SystemExit('cases drop <task> <id> [<id> ...]')
    ids, gaps = list(dict.fromkeys(ids)), []   # a repeated id drops once

    def change(x):
        nonlocal gaps
        c, me = x.get('cases') or {}, me_agent()
        rows = {str(e.get('id')): (k, e) for k in ('cases', 'checks', 'qualities', 'unchanged') for e in c.get(k) or [] if isinstance(e, dict)}
        if miss := [i for i in ids if i not in rows]:
            raise SystemExit(f'cases drop: {tid} has no row {", ".join(miss)}; its ids: {", ".join(rows)}. Nothing was dropped.')
        if theirs := [f'{i} ({rows[i][1]["by"]})' for i in ids if rows[i][1].get('by') not in (None, me) and owner_active(rows[i][1]['by'])]:
            raise SystemExit(f'cases drop: {", ".join(theirs)} belong to a live agent: it drops them. Nothing was dropped.')
        for i in ids:
            k, e = rows[i]
            c[k].remove(e)
            x.setdefault('cleared', []).append({'id': i, 'field': k, 'value': e, 'at': kit_stamp(), 'by': me})
        gaps, x['cases'] = cases_gaps(c), c
    task_index(tid, change)
    print(f'cases {tid}: dropped {", ".join(ids)}; publish the docs again (doc --key {tid}:testing-ai / testing-doc)'
          + (f'; render refuses until fixed: {"; ".join(gaps)}' if gaps else ''))
    return 0


def fmt_line(f, s):
    """A title / subject format ({type} {scope} {change} {task} {tag} {code} {repo}): empty () and a dangling ' -' dropped."""
    vals = {'tag': TAG if is_task_id(s.get('task')) or not s.get('task') else '', **{k: str(v) for k, v in s.items() if v and not isinstance(v, (list, dict))}}
    if TAG and '{tag}{task}' in f and vals.get('task', '').upper().startswith(TAG.upper()):
        vals['task'] = vals['task'][len(TAG):]
    keep = []   # a filled placeholder -> a sentinel while the empty ones' () and ' -' are dropped
    out = re.sub(r'\{(\w+)\}', lambda m: (keep.append(vals[m.group(1)]) or f'\x00{len(keep) - 1}\x00') if vals.get(m.group(1)) else '', f)
    out = re.sub(r'\s{2,}', ' ', re.sub(r'\s+-\s*(?=\(|$)', ' ', re.sub(r'\s*\(\s*\)', '', out))).strip()
    return re.sub(r'\x00(\d+)\x00', lambda m: keep[int(m.group(1))], out)


_NAMING = []
KEY_RX = r'([A-Z]{2,6}-[A-Z]{2,6}-\d{2,})(?:\.\d+)?(?=\s|$)'


def naming():
    """kitbag_naming.py (a kitbag plugin, with kitbag's names): make / clean / naming_cfg; None without the plugin (naming off)."""
    p = os.path.join(KIT_DIR, 'kitlib', 'bossy', 'kitbag_naming.py')
    if not _NAMING and not os.path.isfile(p):
        return None
    if not _NAMING:
        import kitbag
        sp = importlib.util.spec_from_file_location('kitbag_naming', p)
        m = importlib.util.module_from_spec(sp)
        m.__dict__.update({n: v for n, v in vars(kitbag).items() if not n.startswith('__')})
        sp.loader.exec_module(m)
        _NAMING.append(m)
    return _NAMING[0]


_KEYS = {}
naming_on = lambda: bool((n := naming()) and n.naming_cfg()['areas'])


def task_key(tid):
    """Kit key (naming on): spec, kit table (dec-60), old name prefix; '' if none."""
    if not tid or not naming_on() or not is_task_id(tid):
        return ''
    if tid not in _KEYS:
        _KEYS[f'name:{tid}'] = nm = str((t := task(tid)).get('name') or '')
        _KEYS[tid] = ((state_read(task_file(tid)) or {}).get('spec') or {}).get('key') or naming().meta_read(t.get('description')).get('key') or ((m := re.match(KEY_RX, nm)) and m[1]) or ''
    return _KEYS[tid]


def _line_vals(s, k):
    """A one-line format's values (fmt_line placeholders), the branch tag."""
    return {'tag': TAG if is_task_id(s.get('task')) or not s.get('task') else '', **{x: str(v) for x, v in {**s, 'key': k}.items() if v and x in ('type', 'scope', 'change', 'task', 'key', 'code', 'repo') and not isinstance(v, (list, dict))}}


def render_title(s):
    """MR / PR title: mrTitleFormat when set; else a keyed task -> naming (`... [<KEY>]`); else mr-title.json."""
    k = str(s.get('key') or '') or task_key(s.get('task'))
    fmt = CFG.get('mrTitleFormat') or ''
    if k and not fmt:
        return naming().make('mr', {'type': s.get('type'), 'scope': s.get('scope'), 'summary': s.get('change') or s.get('summary'), 'key': k})
    return fmt_line(fmt, {**s, 'key': k}) if fmt else plugin('docs').render('mr-title', _line_vals(s, k))


def mr_spec_title(s):
    """mr --spec: the spec's own `title`, else render_title; `draft: true` puts 'Draft: ' first (proof.py wrap_mr: no proof gate yet)."""
    t = str(s.get('title') or '').strip() or render_title(s)
    return f'Draft: {t}' if s.get('draft') and not re.match(r'(?i)^(draft|wip)\s*:', t) else t


def customer_visible(s):
    """The body's 'Customer-visible change: Yes|No' (precheck BODY-LINES blocked 7+ MRs without it): spec customerVisible, else Yes for
    feat / fix / perf / revert (type, else the title's); '' when the summary already holds the line (one line, never two)."""
    if re.search(r'(?im)^Customer-visible change:\s*(Yes|No)\b', str(s.get('summary') or s.get('change') or '')):
        return ''
    v = s.get('customerVisible')
    ty = str(s.get('type') or (re.match(r'(?i)^(?:draft:\s*)?(\w+)', str(s.get('title') or '')) or [0, ''])[1]).lower().rstrip('!')
    v = ty in ('feat', 'fix', 'perf', 'revert') if v is None or v == '' else v
    return 'Yes' if (v if isinstance(v, bool) else str(v).strip().lower() in ('yes', 'true', '1', 'y')) else 'No'


def commit_data(s):
    """formats/commit.json data: the subject when naming or the legacy commitFormat makes it, the body rows, trailers."""
    k = str(s.get('key') or '') or task_key(s.get('task'))   # naming: the MR title's form, <type>(<scope>): <change> [<KEY>]
    cf = '' if s.get('conventional') else CFG.get('commitFormat')   # a kit tree keeps its type: an org's commitFormat dropped it (33bb28d17)
    subj = naming().make('mr', {**s, 'summary': s.get('change'), 'key': k}) if k and not cf else fmt_line(cf, {**s, 'key': k}) if cf else ''
    body = [{x: c[x] for x in ('text', 'technical') if c.get(x)} for c in s.get('changes') or [] if c.get('text')]
    return {**_line_vals(s, k), 'subject': subj, **({'legacy': True} if cf else {}), 'body': body + ([{'spec': ', '.join(map(str, _as_list(s['specIds'])))}] if _as_list(s.get('specIds')) else []),   # the S-ids this commit builds
            'trailers': [str(x) for x in s.get('trailers') or []]}


def render_commit(s):
    return plugin('docs').render('commit', commit_data(s))


def check_ok(result):
    """A checksRun result that passed: PASS, PASSED, OK, 0, empty, or a runner count '52 passed' with no failures ('52 passed, 1 failed' is not)."""
    r = str(result or '').strip()
    return r.upper() in ('PASS', 'PASSED', 'OK', '0') or bool(re.match(r'(?i)^(?:\d+\s+(?:failed|failures?|errors?|skipped),\s*)*[1-9]\d*\s+passed\b', r) and not re.search(r'(?i)\b[1-9]\d*\s+(fail(ed|ures?)?|errors?)\b', r))


def mr_body_data(s):
    """formats/mr-body.json data from an MR spec; the Local env row from the loop checkpoint when the spec has none."""
    t = s.get('task') or ''
    url = s.get('taskUrl') or (t and is_task_id(t) and ((_tracker('url', t) or '').strip().splitlines() or [''])[-1])
    ev = '' if s.get('localEnv') or not t else local_pass(t)[1]
    loop = s.get('localEnv') or (f'{s.get("env") or "local"}: {ev}' if ev else 'none')
    checks = s.get('checksRun') or []
    rows = [['Checks', ' · '.join(f'{c["name"]} {"✅" if check_ok(c.get("result", "")) else "❌ " + str(c.get("result") or "no result")}' for c in checks) or 'none'],
            ['Local env', loop], ['Not run', s.get('notRun') or 'nothing'], ['UI', s.get('ui') or 'not a UI change'],
            ['Pure logic', s.get('pureLogic') or 'none'], ['Regression', s.get('regression') or 'not a fix']]
    sp = _as_list(s.get('specIds'))
    return {'task': t, 'url': url or '', 'summary': str(s.get('summary') or s.get('change') or ''), 'visible': customer_visible(s), 'changes': [{x: c[x] for x in ('text', 'technical') if c.get(x)} for c in s.get('changes') or []],
            'tested': [{'check': a, 'result': b} for a, b in rows], 'risks': [{'text': r['text']} for r in s.get('risks') or [] if r.get('text')]
            + [{'kind': 'limits', 'value': str(s.get('limits') or '')}, {'kind': 'after', 'value': str(s.get('afterDeploy') or '')}],
            'mrWord': mr_word(), 'siblings': [link_refs(x) for x in s.get('siblings') or []], 'specIds': [str(x) for x in sp], 'ver': (spec_rec(t).get('version') or '') if sp else ''}


def render_mr_body(s):
    return plugin('docs').render('mr-body', mr_body_data(s))



_MR_URLS = {}


def mr_link(ref):
    """repo!iid -> [repo!iid](full MR URL) via the git-host adapter's mr.url (owner: comments and MR bodies link full URLs,
    never a bare ref); no URL (unknown repo, no host): the ref as is. _kit.host.format_mr_link, the same."""
    r = _norm_ref(ref)
    if not r:
        return str(ref)
    if not _MR_URLS.get(r):   # a failed lookup is not cached
        host = host_kind(GITLAB_HOST)
        try:
            out = _host('mr.url', type=host, repo=_ref_path(host, r[0]), n=r[1]) if host else ''
        except (Exception, SystemExit) as e:   # a host error never fails the render: the ref stays
            print(f'[render] {ref}: no MR URL ({str(e)[:120]})', file=sys.stderr)
            out = ''
        u = (str(out.get('raw') or '') if isinstance(out, dict) else str(out or '')).strip().splitlines()
        _MR_URLS[r] = u[-1].strip() if u and re.match(r'^https?://[^/\s]+/\S+$', u[-1].strip()) else ''
    return f'[{ref}]({_MR_URLS[r]})' if _MR_URLS[r] else str(ref)


def link_refs(text):
    """Every bare MR ref (repo!iid) in a rendered text -> its full-URL link; refs inside a link or a `code span` stay."""
    rx = r'(?<![\[\w/.!-])([\w.-]+(?:/[\w.-]+)*!\d+)(?![\w\]])'
    return ''.join(p if p.startswith('`') else re.sub(rx, lambda m: mr_link(m.group(1)), p) for p in re.split(r'(`[^`]*`)', str(text or '')))


SPEC_NEEDS = {'mr-body': ('type', 'change', 'summary'), 'mr-title': ('type', 'change'), 'commit': ('type', 'change'),
              'final-report': ('role',), 'retro': ('date',),
              'wave-brief': ('name', 'today', 'agents', 'mandate')}


def spec_gaps(s, kind):
    """What a spec lacks for its kind (SPEC_NEEDS) + change entries without text; a bare string item becomes {"text": it}."""
    for k in ('changes', 'risks'):   # retro: render commit crashed 2x on 'str' object has no attribute 'get'
        if isinstance(s.get(k), (str, list)):
            s[k] = [{'text': c} if isinstance(c, str) else c for c in ([s[k]] if isinstance(s[k], str) else s[k])]
    return [k for k in SPEC_NEEDS.get(kind, ()) if not s.get(k)] + [f'{k}[{i}].text' for k in ('changes', 'risks') for i, c in enumerate(s.get(k) or [])
                                                                   if not isinstance(c, dict) or k == 'changes' and not c.get('text')]


# templates.md "Final reports": each role's JSON keys in reading order (others: the generic shape)
REPORT_KEYS = {'devy': ('mrs', 'localTest', 'doc', 'done', 'deferred', 'needsDecision', 'seed', 'hooks', 'disputes'),
               'revy': ('findings',), 'checky': ('summary', 'report', 'rule', 'results'),
               'kitty': ('branch', 'commits', 'fixed', 'proposed', 'ask', 'report', 'next'),
               'briefy': ('specs', 'brief', 'contracts', 'areas', 'order', 'impact', 'openQuestions', 'launchArgs', 'messaged', 'decisions'),
               'datay': ('items', 'leftovers', 'decisions'),
               'opsy': ('env', 'mrs', 'shape', 'prechecks', 'verify', 'recorded', 'inTest', 'rollback', 'watch'),
               'rechy': ('answer', 'findings', 'recommendation', 'confidence', 'unread', 'decisions'),
               'vidy': ('answer', 'timeline', 'steps', 'errors', 'proof', 'confidence', 'gaps', 'index', 'frames', 'tokens'),
               'watchy': ('env', 'window', 'baseline', 'sources', 'signatures', 'bugs', 'comments', 'escalation', 'nextWindow'),
               '*': ('result', 'links', 'next')}   # templates.md "Final reports" (devtools.tests: every role there has a row)


def render_report(s):
    return plugin('docs').render('final-report', report_data(s))   # formats/final-report.json


def report_data(s):
    """A crew member's final report (role JSON): one row per key, lists joined with ' · ', objects as 'key value' pairs."""
    val = lambda v: ' · '.join(val(x) for x in v) if isinstance(v, list) else ' '.join(f'{k} {val(x)}' for k, x in v.items() if x not in (None, '', [])) \
        if isinstance(v, dict) else str(v)
    keys = REPORT_KEYS.get(s.get('role'), REPORT_KEYS['*'])
    keys = list(keys) + [k for k in s if k not in keys and k not in ('role', 'agent')]   # never drop a key: listed ones first
    return {'head': f'**{s.get("role", "agent")}** {s.get("agent", "")}'.rstrip(), 'rows': [{'key': k, 'value': val(s[k])} for k in keys if s.get(k) not in (None, '', [], {})]}


def render_retro(s):
    return plugin('docs').render('retro', s)   # skills/bossy/assets/formats.json


def _oq(q):
    """An openQuestions entry: {question, blocks, answers}; a plain string is a question the Spike phase (rechy) answers."""
    return {'question': q, 'answers': 'rechy'} if isinstance(q, str) else dict(q or {})


def wave_ids(s):
    """Area ids say what the area covers (owner 2026-11-24): <feature>-<topic> (ask-prompts: AREA code + area text words; a tie
    -2), dependsOn and contract producers / consumers with them; a typed word id stays; numbered area-<AREA>[-n]: refused at render."""
    s = grouped(s)
    if not naming_on():
        return s
    n, used, new = naming(), {a['id'] for a in s['agents']}, {}
    cfg = n.naming_cfg()
    for a in s['agents']:
        if re.match(r'^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$', a['id']):
            continue
        key = task_key(a.get('task') or s.get('task') or '')
        code = key.split('-')[1].lower() if key else ''
        drop = {code, *re.findall(r'[a-z0-9]+', cfg['areas'].get(code.upper(), '').lower())}
        base = '-'.join(x for x in (code, n.name_slug(a.get('area') or a.get('items') or '', drop, 1 if code else 2)) if x)
        if not base or (not key and '-' not in base):
            continue
        i = 1
        while (cand := base if i == 1 else f'{base}-{i}') in used:
            i += 1
        used.add(cand)
        new[a['id']] = cand
    sub = lambda v: [sub(x) for x in v] if isinstance(v, list) else re.sub(r'[^,;\s]+', lambda m: new.get(m[0], m[0]), str(v)) if v else v
    return {**s, 'contracts': [{**c, 'producer': sub(c.get('producer')), 'consumers': sub(c.get('consumers'))} for c in s.get('contracts') or []], 'agents': [{**a, 'id': new.get(a['id'], a['id']), **({'dependsOn': [new.get(p, p) for p in a['dependsOn']]} if a.get('dependsOn') else {})}
                            for a in s['agents']]}


def grouped(s):
    """buildy.grouping (area: tasks of one area on the same repo and paths -> one agent, one MR per repo; the spec's grouping wins): precheck.py group_areas."""
    return globals().get('group_areas', lambda x, m: x)(s, s.get('grouping') or step('buildy.grouping', CFG) or 'area')


def run_label(s):
    """'<KEY> <short title>' of a wave's task (naming on; '' without a key): the title without key, [Type] and 'Area:'."""
    tid = s.get('task') or next((a['task'] for a in s['agents'] if a.get('task')), '')
    if not (key := task_key(tid)):
        return ''
    rest = re.sub(rf'^(?:{re.escape(key)}\S*\s+)?(?:\[[^\]]+\]\s*)?(?:[^:]{{1,30}}:\s*)?', '', _KEYS.get(f'name:{tid}', ''))
    return f'{key} {" ".join(rest.split()[:7])}'.strip()


def wave_order(s):
    """Areas in waves (owner 2026-11-23): an area waits on its dependsOn and its consumed contracts' producers; wave n = areas
    whose waits sit in earlier waves; a cycle is the last row. -> [(wave, [ids])], {id: [waits]}.
    A contract entry names its area first ("<area> <class> label"); a contract wait that closes a cycle against dependsOn is
    skipped with a warning (briefy-52 2026-12-09: a shared tool name drew a false cycle)."""
    ids = [a['id'] for a in s['agents']]
    ws = lambda v: [e.split()[0] for e in (v if isinstance(v, list) else re.split(r'[,;]', str(v or ''))) if str(e).split()]   # first token per entry
    waits = {a['id']: set(a.get('dependsOn') or []) for a in s['agents']}

    def reaches(a, b, seen=()):   # a waits on b, directly or through others
        return a == b or any(reaches(x, b, (*seen, a)) for x in waits.get(a, ()) if x not in seen)
    for c in s.get('contracts') or []:
        for con in (x for x in ws(c.get('consumers')) if x in waits):
            for prod in (x for x in ws(c.get('producer')) if x != con):
                if reaches(prod, con):
                    print(f'WARN [waves] contract {c.get("name") or "?"}: {con} after {prod} closes a cycle against dependsOn: skipped', file=sys.stderr)
                else:
                    waits[con].add(prod)
    waits, left, waves = {k: sorted(v & set(ids)) for k, v in waits.items()}, list(ids), []
    for _ in range(len(ids)):   # each round places one area at least, or ends on a cycle
        if not left:
            break
        ready = [a for a in left if not set(waits[a]) & set(left)]
        waves.append((len(waves) + 1, ready) if ready else ('cycle', left))
        left = [a for a in left if a not in ready] if ready else []
    return waves, waits


def order_tasks(s):
    """<brief>.order.json for `crafty.py tracker order <parent> -Apply`: per area task its wave label (naming on: tag wave-<n>) and the tasks it waits on
    (an area sharing its task with another: skipped, its subtask gets links once made)."""
    waves, waits = wave_order(s)
    tk = {a['id']: a.get('task') or s.get('task') or '' for a in s['agents']}
    shared = {t for t in tk.values() if t and list(tk.values()).count(t) > 1}
    return {'parent': s.get('task') or '', 'tasks': [{'task': tk[a], 'area': a, 'wave': s.get('wave') or (f'{s["name"]} wave {w}' if w != 'cycle' else ''),
             'waitsOn': sorted({tk[d] for d in waits[a] if tk[d] and tk[d] != tk[a]})} for w, grp in waves for a in grp if tk[a] and tk[a] not in shared]}


def wave_brief_data(s):
    """formats/wave-brief.json data from briefy's spec (templates.md "Wave brief"); wraps keep the wave-brief line width."""
    s = wave_ids(s)
    yn = lambda v: f'yes: {v}' if isinstance(v, str) and v else ('yes' if v else 'no')
    rows = lambda keys, xs: [[str(x.get(k) or '') for k in keys] for x in xs]
    wrap = lambda t: __import__('textwrap').wrap(t, prose_width('wave-brief') - 2, break_long_words=False, break_on_hyphens=False)
    specs = ' · '.join(f'{t} v{r.get("version")} {r.get("url")}' for t in s['specs'] if (r := spec_rec(t)).get('url') and not r.get('retired')) if s.get('specs') else None
    return {'name': s['name'], 'date': s.get('date') or time.strftime('%Y-%m-%d'), 'kitDir': s.get('kitDir') or '<kit>', 'today': wrap(f'**Today:** {s.get("today") or "—"}'),
            'items': str(s.get('items') or '—'), 'decisions': str(s.get('decisions') or 'none'), 'localEnv': str(s.get('localEnv') or 'none'), 'testEnv': str(s.get('testEnv') or '—'),
            'repos': rows(('repo', 'checkout', 'target', 'linkFrom', 'migrations'), s.get('repos') or []),
            'agents': [r[:3] + [', '.join(f'`{g}`' for g in a.get('paths') or []) or 'any'] + r[3:] + [yn(a.get('complex'))]
                       for r, a in zip(rows(('id', 'items', 'area', 'repos', 'migrationRange', 'services'), s['agents']), s['agents'])],
            'overlaps': str(s.get('overlaps') or 'none'), 'contractsFile': s.get('contractsFile') or s['name'] + '.contracts.md', 'crossing': len(s.get('contracts') or []),
            **({'specsOn': True, 'specs': specs} if specs is not None else {}), 'branch': s.get('branch') or 'f/<tag><task>-<slug>', 'tracker': str(s.get('tracker') or '—'),
            'limits': f'{prose_limits("mr-title") or "mr-title"}; {prose_limits("mr-body") or "mr-body"}',   # where devy reads first (render_wave_brief wraps)
            'order': [[str(w), ', '.join(g), ', '.join(sorted({a.get('task') or s.get('task') or '—' for a in s['agents'] if a['id'] in g})), ', '.join(sorted({d for x in g for d in wo[x]})) or '—']
                      for wv in [wave_order(s)] for wo in [wv[1]] for w, g in wv[0]],
            'questions': [f'{q.get("question", "")} · blocks {q.get("blocks") or "—"} · answers: {q.get("answers") or "owner"}' for q in map(_oq, s.get('openQuestions') or [])]}


def render_wave_brief(s):
    """The wave brief (formats/wave-brief.json); the contracts file and the /buildy args come from the same spec (wave_files)."""
    tw, w = __import__('textwrap').fill, prose_width('wave-brief')
    return '\n'.join(x if len(x) <= w or x[:1] == '|' else tw(x, w - 2, break_long_words=False, break_on_hyphens=False) for x in plugin('docs').render('wave-brief', wave_brief_data(s)).split('\n'))


def contracts_data(s):
    """formats/contracts.json data: one row per contract crossing areas."""
    return {'name': s['name'], 'contracts': [[str(c.get(k) or '') for k in ('name', 'type', 'producer', 'consumers', 'order')] + ['yes' if c.get('compatible') else 'no'] for c in s.get('contracts') or []]}


WAVE_MODES = {'fix': 'bugfix', 'bug': 'bugfix', 'bugs': 'bugfix', 'build': 'feature', 'feat': 'feature', 'new': 'feature'}


def wave_mode(m):
    """buildy.js takes only feature | bugfix | resume (2026-12-02: a brief's mode 'fix' failed the launch): synonyms mapped, the rest refused."""
    m = WAVE_MODES.get(str(m or 'feature').strip().lower(), str(m or 'feature').strip().lower())
    if m not in ('feature', 'bugfix', 'resume'):
        raise ValueError(f"mode '{m}' is not a /buildy mode: feature, bugfix or resume")
    return m


def keep_appended(path, new):
    """A re-render keeps what the wave appended to the brief or contracts file: rechy findings, rule changes and decide ask blocks
    (tidy-24 / tidy-27: a re-render dropped them)."""
    old, rc, fx = '', r'(?m)^#+ Rule changes during the wave.*\n', r'(?ms)^#+ Findings \(rechy\)[^\n]*\n(.*?)(?=^#{1,2} |\Z)'
    with contextlib.suppress(OSError, UnicodeDecodeError), open(path, encoding='utf-8') as fh:
        old = fh.read()
    if (fo := re.search(fx, old)) and not fo.group(1).strip().startswith('n/a') and (fn := re.search(fx, new)):
        new = new[:fn.start(1)] + fo.group(1) + new[fn.end(1):]
    if (m := re.search(rc, old)) and (n := re.search(rc, new)):
        return new[:n.end()] + old[m.end():]
    m = re.search(r'(?m)^#+ (?:DECISION NEEDED|Owner decisions)', old)
    return new.rstrip('\n') + '\n\n' + old[m.start():] if m else new


def wave_files(s, brief_path):
    """{path: text} beside the brief: <name>.contracts.md (appended rule changes and decisions kept) and <name>.args.json (/buildy launch args); same spec, no retyping."""
    stem, s = os.path.splitext(brief_path)[0], wave_ids(s)
    con = keep_appended(f'{stem}.contracts.md', plugin('docs').render('contracts', contracts_data(s)))
    keep = ('id', 'items', 'area', 'paths', 'note', 'kind', 'complex', 'model', 'effort', 'dependsOn', 'migrations', 'branch', 'branches', 'debate', 'task', 'tasks', 'shipAlone', 'localWaiver', 'specIds')   # buildy's agent keys
    if not s.get('run') and naming_on() and (n := naming()):   # buildy-<brief words>, once per brief (owner 2026-11-24)
        old = ''
        with contextlib.suppress(OSError, ValueError, AttributeError), open(f'{stem}.args.json', encoding='utf-8') as fh:
            old = json.load(fh).get('run') or ''
        s = {**s, 'run': old or n.next_name('buildy', s.get('name') or '')}
    # migrationRange = the area's `migrations`; startAfter: area ids -> dependsOn, else the note
    ids = {a.get('id') for a in s['agents']}
    sa = lambda a: [x for x in (a.get('startAfter') if isinstance(a.get('startAfter'), list) else [a.get('startAfter')]) if x]
    ags = [{**a, 'migrations': a.get('migrations') or a.get('migrationRange'),
            'dependsOn': list(dict.fromkeys([*(a.get('dependsOn') or []), *[x for x in sa(a) if x in ids]])),
            'note': '; '.join(filter(None, [a.get('note'), *[f'start after: {x}' for x in sa(a) if x not in ids]]))} for a in s['agents']]
    args = {'brief': os.path.abspath(brief_path).replace('\\', '/'), 'agents': [{k: a[k] for k in keep if a.get(k) not in (None, '', [], False)} for a in ags],
            'mode': wave_mode(s.get('mode')), 'mandate': s['mandate'], **({'task': s['task']} if s.get('task') else {}),
            **({'run': s['run']} if s.get('run') else {}),   # buildy reads `run`, never `name` (its args check refuses unknown keys)
            **({'label': lb} if (lb := s.get('label') or run_label(s)) else {}),   # N3 '<KEY> <short title>': board show, dashboard
            'openQuestions': [q['question'] for q in map(_oq, s.get('openQuestions') or []) if q['question'] and (q.get('answers') or '') == 'rechy'],
            **({'holdMerge': s['holdMerge']} if s.get('holdMerge') else {}), **({'localWaiver': s['localWaiver']} if s.get('localWaiver') else {}), **({'kitDir': s['kitDir']} if s.get('kitDir') else {})}
    return {f'{stem}.contracts.md': con, f'{stem}.args.json': json.dumps(args, ensure_ascii=False, indent=1) + '\n',
            f'{stem}.order.json': json.dumps(order_tasks(s), ensure_ascii=False, indent=1) + '\n'}


# ---- spec: one versioned spec doc per task or standing subject; its S-ids are cited by cases, commits, MRs and QA results
SPEC_KINDS, SPEC_LISTS = ('feature', 'bug', 'subject'), {'rules': 'id', 'decisions': 'id', 'users': 'who', 'metrics': 'metric', 'glossary': 'term'}
# per kind (f / b / s), every section always rendered (owner dec-0001): (field, kinds, heading, purpose, the plain-words questions briefy asks);
# {"na": "<why>"} = does not apply; a '#' heading nests under the one before
SPEC_SECTIONS = (
    ('summary', 'fbs', 'Summary', 'one line: what changes, for whom (bug: ~10 words)', 'In one sentence, what will be different for users?'),
    ('impact', 'b', 'Impact', 'who is hit, how many, since when, severity, workaround', 'Who is hit and how badly? Since when? Is there a workaround?'),
    ('problem', 'f', 'Problem and evidence', 'the pain, who feels it, the proof, the cost of doing nothing', 'What hurts today and for whom? What shows it (tickets, numbers, quotes)? What if we do nothing?'),
    ('metrics', 'f', 'Success metrics', 'number, target, by when', 'How will you know it worked? Which number moves, by how much, by when?'),
    ('scope', 'f', 'Scope, no-gos and appetite', 'in, out, the time budget', 'What must be in the first version? What are we not doing? How much time is it worth?'),
    ('purpose', 's', 'Purpose and boundary', 'what the subject covers, where it stops', 'What is this part of the product for? Where does it stop?'),
    ('glossary', 's', 'Glossary', 'domain terms, one line each', 'Which words do your users use that we must use the same way?'),
    ('users', 'f', 'Users and flows', 'who, step by step', 'Who uses it? Walk me through what they do, start to finish.'),
    ('users', 's', 'Actors and flows', 'roles and their main flows', 'Who touches it, and what does each one do?'),
    ('repro', 'b', 'Reproduce', 'steps, env / build, frequency, expected, actual, evidence', 'What did you do, what did you expect, what happened? Every time?'),
    ('regression', 'b', 'Regression range', 'last good version or date, first bad', 'Did it ever work? When did it stop?'),
    ('rootCause', 'b', 'Root cause', 'trigger vs root cause, the 5-whys chain', 'What set it off, and why could that happen at all?'),
    ('fix', 'b', 'Fix and rules', 'how it is fixed; the S-ids it must hold below', 'What is the right behaviour, exactly?'),
    ('rules', 'fs', 'Behaviour rules', 'S1..Sn, one testable rule each with Given / When / Then; edge cases under their rule', 'What must always happen? What when it is empty, too big, not allowed or done twice?'),
    ('rules', 'b', '### Rules', 'the S-ids the fix holds (new or existing)', 'Which rule did it break, and which new rule keeps it fixed?'),
    ('algorithm', 'fs', 'Algorithm', 'the core logic in plain steps: inputs, steps and branches, outputs, limits, failures; enough to build it without the code (n/a only for a pure UI or text change)',
     'What goes in and what comes out? What are the steps, and where does it branch? What are the limits, and what happens when a step fails?'),
    ('algorithm', 'b', '### Fix algorithm', 'the corrected logic in plain steps: inputs, steps and branches, outputs, limits, failures', 'Step by step, what must the code now do?'),
    ('design', 'f', 'Design', 'approach, impacted modules, contracts, at least one diagram chosen by need: C4 context / container (structure), sequence (interactions), '
     'state (lifecycles), flowchart (the algorithm), ER (data)', 'Does this picture match how you see it working?'),
    ('ui', 'f', 'UI screens and states', 'screens; empty / loading / error / success; the theme rule', 'Which screens change? What does the user see when nothing is there, while it loads, or when it fails?'),
    ('crossCutting', 'f', 'Cross-cutting', 'one line each or "none": security and privacy, permissions, performance budget, observability, accessibility, i18n, cost, backward compatibility',
     'Who must not see this? How fast must it feel? Any language or accessibility need?'),
    ('dataModel', 's', 'Data model and states', 'entities, a state-machine diagram, invariants', 'What states can it be in? What must never happen?'),
    ('interfaces', 's', 'Interfaces', 'APIs, jobs, integrations (contracts file rows)', 'Which screens, systems or jobs talk to it?'),
    ('quality', 's', 'Quality scenarios', 'performance, security, availability as concrete scenarios', 'How many, how fast, who may see what?'),
    ('detection', 'b', 'Detection gap', 'why tests or monitoring missed it, the regression test added', 'Why did no test or alert catch it?'),
    ('dataRepair', 'b', 'Data repair', 'rows to fix, backfill, customers to tell', 'Was any data saved wrong that we must fix?'),
    ('risks', 'f', 'Risks and rabbit holes', 'risk -> mitigation; what could make it take much longer', 'What worries you? What could make this take much longer?'),
    ('risks', 's', 'Risks and tech debt', 'known weak spots', 'Which parts break often or are hard to change?'),
    ('rollout', 'fb', 'Rollout', 'flag, migration / backfill, rollback, who is told (bug: the hotfix path)', 'Everyone at once or a few customers first? If it goes wrong, what do we switch back?'),
    ('tests', 'f', 'Acceptance and test strategy', 'each S-id -> test layer and env', 'Which test, on which env, proves each rule?'),
    ('dependencies', 'f', 'Dependencies', 'other teams, vendors, tasks', 'Do we wait on anyone else?'),
    ('decisions', 'fbs', 'Decisions', 'one row per choice (MADR): drivers, options, chosen, why, confirm-by', 'Which ways could we do this? What matters most when choosing? How will we know the choice held?'),
    ('questions', 'fbs', 'Open questions', 'the spec stays draft while any remain', ''),
)
# the parts of an object-valued section: each is answered, 'n/a' or asked
SPEC_PARTS = {'impact': ('who', 'howMany', 'since', 'severity', 'workaround'), 'problem': ('pain', 'evidence', 'costOfNothing'), 'scope': ('in', 'out', 'appetite'),
              'purpose': ('covers', 'boundary'), 'repro': ('steps', 'env', 'frequency', 'expected', 'actual', 'evidence'), 'regression': ('lastGood', 'firstBad'),
              'rootCause': ('trigger', 'cause', 'whys'), 'fix': ('approach',), 'algorithm': ('inputs', 'steps', 'outputs', 'limits', 'failures'),
              'design': ('approach', 'modules', 'contracts', 'diagrams'), 'ui': ('screens', 'states', 'theme'),
              'crossCutting': ('security', 'permissions', 'performance', 'observability', 'accessibility', 'i18n', 'cost', 'compatibility'),
              'dataModel': ('entities', 'diagrams', 'invariants'), 'detection': ('why', 'test'), 'rollout': ('flag', 'migration', 'rollback', 'tell')}
SPEC_LABELS = {'howMany': 'How many', 'costOfNothing': 'Cost of doing nothing', 'in': 'In', 'out': 'Out (no-gos)', 'lastGood': 'Last good', 'firstBad': 'First bad',
               'cause': 'Root cause', 'whys': '5 whys', 'i18n': 'i18n', 'compatibility': 'Backward compatibility', 'tell': 'Who is told', 'enable': 'How to enable',
               'theme': 'Theme rule', 'env': 'Env / build', 'security': 'Security and privacy', 'performance': 'Performance budget', 'test': 'Regression test added'}
SPEC_DIAGRAMS = ('design', 'dataModel')   # feature / subject: at least one diagram here unless n/a with a reason
MMDC_PIN = '12.2.0'   # mermaid-cli, installed by spec setup into <runtime>/tools/mmdc
SPEC_FIELDS = """spec JSON (devtools.py spec write; merged into the stored spec: lists by key, objects by part, a list part whole): kind feature|bug|subject · title
 · change (what changed and why: every version after v1) · the kind's sections (spec template <kind> prints each key, purpose and
 question): a value, an object of its parts, or {"na": "<why>"}; a missing one is open (rendered as its question; the spec stays draft).
 Shapes: rules [{id: S1, text, acceptance (Given / When / Then), status: removed}] (an id is never reused) · edges [{text, rule: S1}]
 (rendered under its rule) · decisions [{id, question, drivers, options: [{id: A, text, pros, cons}], chosen, why, confirm, by}] ·
 users [{who, flow}] · metrics [{metric, target, by}] · glossary [{term, meaning}] · risks [{text, mitigation}] · tests [{rule, layer,
 env}] · algorithm {inputs, steps [..], outputs, limits, failures} (or pseudocode) · design {approach, modules [..], contracts [{name,
 ref}], diagrams [{title, type: c4|sequence|state|flowchart|er, mermaid}]} (feature: at least one diagram; dataModel the same for a
 subject) · crossCutting {security, permissions, performance, observability, accessibility, i18n, cost, compatibility} · other
 objects: the parts spec template names. Old fields (goal, nonGoals, options, approach, impact, contracts, diagrams, edges,
 repro.rootCause) map onto these on read.
Interview (briefy, the architect; people are the business owners): spec questions <key> prints every open section and part as one
 question; batch them to the owner (bossy.py decide ask, via the coordinator), never guess; write each answer back (or n/a + why).
Diagram images: spec setup (once per machine: mmdc pinned into <runtime>/tools); without it the Mermaid source block stays."""


def spec_rec(key):
    """The published spec record of a task or subject (<key>:spec), else the one the task links (task index specKey)."""
    r = _pub_read(f'{key}:spec') if key else {}
    if not r.get('data') and key and (sk := (state_read(task_file(key)) or {}).get('specKey')) and sk != key:
        r = _pub_read(f'{sk}:spec')
    return r


def spec_shape(s):
    """Shape errors that refuse a write (kind, S-id form, an id twice)."""
    ids = [str(r.get('id')) for r in s.get('rules') or [] if isinstance(r, dict)]
    return ([] if s.get('kind') in SPEC_KINDS else [f'kind ({"/".join(SPEC_KINDS)})']) + ([] if s.get('title') else ['title']) \
        + [f'rule id {i!r}: S<n>' for i in ids if not re.match(r'^S\d+$', i)] + [f'rule {i}: twice' for i in sorted({i for i in ids if ids.count(i) > 1})]


def spec_sections(kind):
    """The kind's sections in doc order (an unknown kind: feature)."""
    k = (kind if kind in SPEC_KINDS else 'feature')[0]
    return [x for x in SPEC_SECTIONS if k in x[1]]


def spec_migrate(s):
    """A spec in the v1 shape (18 sections) -> the per-kind v2 shape; v2 input is returned as is (no rule changes)."""
    s, live = dict(s or {}), lambda v: v not in (None, '', [], {})
    if 'goal' in s:
        g = s.pop('goal')
        s.setdefault('summary', g)
    if isinstance(s.get('scope'), (list, str)) or 'nonGoals' in s:
        sc, ng = s.pop('scope', None), s.pop('nonGoals', None)
        s['scope'] = {**({'in': sc} if live(sc) else {}), **({'out': ng} if live(ng) else {})} if not _na(sc) else sc
    keep = lambda **kv: {k: v for k, v in kv.items() if v}   # only given parts: a partial write never blanks a stored one
    dec = [] if _na(s.get('decisions')) else [{**{k: x for k, x in d.items() if k != 'answer'}, **keep(chosen=d.get('chosen') or d.get('answer'))}
                                              for d in s.get('decisions') or [] if isinstance(d, dict)]
    if 'options' in s:
        o = s.pop('options')
        dec = [{'id': x.get('choice'), 'question': x.get('choice'), **keep(options=x.get('options'), chosen=x.get('chosen'), confirm=x.get('revisit'),
                why='; '.join(y for y in (x.get('why'), x.get('rejected') and f'rejected: {x["rejected"]}') if y))}
               for x in (o if isinstance(o, list) else []) if isinstance(x, dict)] + dec
        s['decisions'] = dec or (s.get('decisions') if _na(s.get('decisions')) else o)
    elif dec:
        s['decisions'] = dec
    old = {k: s.pop(k) for k in ('approach', 'impact', 'contracts', 'diagrams') if k in s and (k != 'impact' or s.get('kind') != 'bug')}   # bug: Impact is its own section
    if old:   # bug -> Fix; subject -> Data model + Interfaces; feature -> Design
        part = {'approach': old.get('approach'), 'modules': old.get('impact'), 'contracts': old.get('contracts'), 'diagrams': old.get('diagrams')}
        part = {k: v for k, v in part.items() if v is not None}
        tgt = {'bug': 'fix', 'subject': 'dataModel'}.get(s.get('kind'), 'design')
        if tgt == 'dataModel':
            if 'contracts' in part:
                s.setdefault('interfaces', part.pop('contracts'))
            s.update({f'earlier {k}': part.pop(k) for k in ('approach', 'modules') if k in part})
        if part:
            s[tgt] = {**(s.get(tgt) if isinstance(s.get(tgt), dict) and not _na(s.get(tgt)) else {}), **part}
    if isinstance(s.get('repro'), dict) and 'rootCause' in s['repro']:
        s['repro'] = dict(s['repro'])
        rc = s['repro'].pop('rootCause')
        if live(rc):
            s.setdefault('rootCause', {'cause': rc})
    return s


def _na(v):
    return isinstance(v, dict) and set(v) == {'na'}


def _open(v):
    return v in (None, '', [], {}) or _na(v) and not str(v['na']).strip()


def _label(k):
    return SPEC_LABELS.get(k) or re.sub(r'(?<=[a-z])([A-Z])', r' \1', k).capitalize()


def spec_diagram_gap(s):
    """'' or the section of a feature / subject spec that needs a diagram (Design / Data model): finish and the interview refuse it."""
    s = spec_migrate(s)
    for f, kinds, head, _, _ in spec_sections(s.get('kind')):
        v = s.get(f)
        dg = v.get('diagrams') if isinstance(v, dict) else None
        if f in SPEC_DIAGRAMS and not _na(v) and not (_na(dg) and str(dg['na']).strip()) \
                and not any(isinstance(x, dict) and str(x.get('mermaid') or '').strip() for x in (dg if isinstance(dg, list) else [dg])):
            return head
    return ''


def spec_questions(s):
    """The interview: one question per open section, part or rule gap (a draft spec is not ready while any is left)."""
    s, out = spec_migrate(s), []
    for f, kinds, head, purpose, q in spec_sections(s.get('kind')):
        v, h = s.get(f), head.lstrip('# ')
        if f == 'questions' or _na(v) and str(v['na']).strip():
            continue
        if _open(v):
            out.append(f'{h} ({purpose}): {q}' + (' (n/a needs its reason)' if _na(v) else ''))
            continue
        if isinstance(v, dict):
            out += [f'{h}: {_label(k)}?' for k in SPEC_PARTS.get(f, ()) if k != 'diagrams' and _open(v.get(k))]
    if (gap := spec_diagram_gap(s)) and not any(x.startswith(gap + ' (') for x in out):
        out.append(f'{gap}: which diagram shows it (C4 context / container, sequence, state, flowchart of the algorithm, ER)? Mermaid source, or n/a + why')
    for r in s.get('rules') or []:
        out += [f'{r.get("id")}: {k}? ({"the rule" if k == "text" else "Given / When / Then"})' for k in ('text', 'acceptance')
                if r.get('status') != 'removed' and not r.get(k)]
    out += [f'{d.get("id")}: which option, and why?' for d in s.get('decisions') or [] if isinstance(d, dict) and not d.get('chosen')]
    return out + ([] if _na(s.get('questions')) else [f'Open: {q}' for q in s.get('questions') or []])


def mmdc_path():
    """The pinned mmdc (spec setup) or one on PATH, else ''."""
    p = os.path.join(kit_path('tools'), 'mmdc', 'node_modules', '.bin', 'mmdc' + ('.cmd' if os.name == 'nt' else ''))
    return p if os.path.isfile(p) else shutil.which('mmdc') or ''


def mmdc_setup():
    """Install the pinned mermaid-cli into <runtime>/tools/mmdc; a local Chrome / Edge is reused (no browser download)."""
    npm, d = shutil.which('npm'), os.path.join(kit_path('tools', create=True), 'mmdc')
    if not npm:
        raise SystemExit('spec setup: npm is not on PATH (install Node.js); diagrams stay Mermaid source blocks')
    from _kit.paths import find_browser   # the kit's one browser list
    exe = find_browser()
    os.makedirs(d, exist_ok=True)
    r = subprocess.run([npm, 'install', '--prefix', d, '--no-audit', '--no-fund', f'@mermaid-js/mermaid-cli@{MMDC_PIN}'], capture_output=True, text=True,
                       errors='replace', timeout=600, env={**os.environ, **({'PUPPETEER_SKIP_DOWNLOAD': '1'} if exe else {})})
    if r.returncode:
        raise SystemExit(f'spec setup: npm install failed (exit {r.returncode}): {(r.stdout + r.stderr)[-300:]}')
    with open(os.path.join(d, 'puppeteer.json'), 'w', encoding='utf-8') as fh:
        json.dump({'executablePath': exe, 'args': ['--no-sandbox']} if exe else {'args': ['--no-sandbox']}, fh)
    return f'mmdc {MMDC_PIN}: {mmdc_path() or d}' + (f' (browser {exe})' if exe else ' (puppeteer browser)')


def _diagram(key, i, d, n=2):
    """A diagram: the image (pinned mmdc renders the Mermaid source; hosted where the doc store hosts evidence) above its source block."""
    src, mmdc, img = str(d.get('mermaid') or '').strip(), mmdc_path(), ''
    if src and mmdc:
        base = doc_path(f'{key}-d{i}-{zlib.crc32(src.encode()):08x}', '')
        pk, png = f'{key}:spec', base + '.png'
        if not os.path.isfile(png):
            with open(base + '.mmd', 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(src + '\n')
            cfg = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(mmdc))), 'puppeteer.json')
            try:
                subprocess.run([mmdc, '-i', base + '.mmd', '-o', png, '-b', 'white', '-s', '2'] + (['-p', cfg] if os.path.isfile(cfg) else []), capture_output=True, timeout=120)
            except (OSError, subprocess.SubprocessError):
                pass
        if os.path.isfile(png):
            hosted = (_pub_read(pk).get('diagramSrc') or {}).get(os.path.basename(png))
            if not hosted and (hosted := ((make_evidence(f'{key} spec diagrams', [png], key=pk).get('files') or {}).get(os.path.basename(png)) or {}).get('src')):
                _pub_update(pk, diagramSrc={**(_pub_read(pk).get('diagramSrc') or {}), os.path.basename(png): hosted})
            if hosted or REPORT_TYPE in ('markdown', 'html'):   # a kept local doc reads the file; a hosted doc needs a hosted image
                img = f'![{d.get("title", "diagram")}]({(hosted or png).replace(chr(92), "/")})\n\n'
            else:
                print(f'[spec] {key}: diagram "{d.get("title", "")}" image not hosted (reports.evidence): kept as Mermaid source', file=sys.stderr)
        else:
            print(f'[spec] {key}: diagram "{d.get("title", "")}" did not render (mmdc {mmdc}): kept as Mermaid source', file=sys.stderr)
    elif src:
        print(f'[spec] {key}: diagram "{d.get("title", "")}" kept as Mermaid source (devtools.py spec setup installs mmdc for an image)', file=sys.stderr)
    kind = f' ({d["type"]})' if d.get('type') else ''
    return f'{"#" * (n + 1)} {d.get("title") or f"Diagram {i}"}{kind}\n\n{img}```mermaid\n{src}\n```'


def _spec_val(k, v, key):
    """One part's Markdown lines."""
    if _na(v):
        return [f'- **{_label(k)}:** n/a — {v["na"]}' if str(v['na']).strip() else f'- **{_label(k)}:** **open**']
    if v in (None, '', [], {}):
        return [f'- **{_label(k)}:** **open**']
    if k == 'diagrams':
        return ['', '\n\n'.join(_diagram(key, i, d if isinstance(d, dict) else {'mermaid': d}) for i, d in enumerate(v if isinstance(v, list) else [v], 1)), '']
    if k == 'contracts' and isinstance(v, list) and all(isinstance(x, dict) for x in v):
        return [f'- **{_label(k)}:**', '', _table(['Contract', 'Contracts file row'], [[x.get('name', ''), x.get('ref', '')] for x in v]), '']
    if k == 'pseudocode':
        return ['- **Pseudocode:**', '', f'```\n{v}\n```', '']
    if isinstance(v, list) and k in ('steps', 'whys'):
        return [f'- **{_label(k)}:**'] + [f'{i}. {x}' for i, x in enumerate(v, 1)]
    if isinstance(v, list):
        return [f'- **{_label(k)}:** ' + '; '.join(str(x) if not isinstance(x, dict) else ' · '.join(str(y) for y in x.values() if y) for x in v)]
    return [f'- **{_label(k)}:** {v}']


def _spec_body(f, v, s, key):
    """One section's body (v answered, never None)."""
    li = lambda xs: '\n'.join(f'- {x}' if isinstance(x, str) else '- ' + ' · '.join(str(y) for y in x.values() if y) for x in (xs if isinstance(xs, list) else [xs]))
    tab = lambda head, keys, xs: _table(head, [[x.get(k, '') if isinstance(x, dict) else (x if k == keys[0] else '') for k in keys] for x in xs])
    if f == 'users' and isinstance(v, list):
        return tab(['Who', 'Flow'], ('who', 'flow'), v)
    if f == 'metrics' and isinstance(v, list):
        return tab(['Metric', 'Target', 'By when'], ('metric', 'target', 'by'), v)
    if f == 'glossary' and isinstance(v, list):
        return tab(['Term', 'Meaning'], ('term', 'meaning'), v)
    if f == 'rules' and isinstance(v, list):
        edges = [e for e in s.get('edges') or [] if not _na(s.get('edges'))]
        ids = [None] + [x.get('id') for x in v]
        rid = lambda e: (e.get('rule') or None) if isinstance(e, dict) else None
        line = lambda e, mark='': f'- {e}' if isinstance(e, str) else f'- {e.get("text", "")}' + (f' ({mark}{rid(e)})' if rid(e) else '')
        rest = [line(e) for r in ids for e in edges if rid(e) == r] + [line(e, 'unknown rule ') for e in edges if rid(e) not in ids]
        return 'One testable rule per S-id; test cases, commits, MRs and QA results cite it.\n\n' + _table(['S-id', 'Rule', 'Acceptance'], [
            [r['id'] + (' (removed)' if r.get('status') == 'removed' else ''), r.get('text') or '**open**', r.get('acceptance') or '**open**'] for r in v]) \
            + ('\n\n**Edge cases** (under their rule)\n\n' + '\n'.join(rest) if rest else '')
    if f == 'decisions' and isinstance(v, list):
        return '\n\n'.join(f'**{d.get("question") or d.get("id")}**' + (f' ({d["id"]})' if d.get('id') and d.get('id') != d.get('question') else '')
                           + f' · drivers: {d.get("drivers") or "—"} · chosen: {d.get("chosen") or "**open**"} · why: {d.get("why") or "—"}'
                           + f' · confirm-by: {d.get("confirm") or "—"}' + (f' · by: {d["by"]}' if d.get('by') else '')
                           + ('\n\n' + tab(['Option', 'What', 'Pros', 'Cons'], ('id', 'text', 'pros', 'cons'), d['options']) if isinstance(d.get('options'), list) and d['options'] else '')
                           for d in v)
    if f == 'risks' and isinstance(v, list):
        return '\n'.join(f'- {r}' if isinstance(r, str) else f'- {r.get("text", "")}' + (f' · mitigation: {r["mitigation"]}' if r.get('mitigation') else '') for r in v)
    if isinstance(v, dict):
        keys = list(SPEC_PARTS.get(f, ())) + [k for k in v if k not in SPEC_PARTS.get(f, ())]
        return '\n'.join(x for k in keys for x in _spec_val(k, v.get(k), key)).strip()
    return li(v) if isinstance(v, list) else str(v)


def render_spec(s, key, ver, log, tasks=()):
    """The spec doc (formats/spec.json): the kind's sections, each always present (answered, 'n/a — <why>' or its purpose +
    open question), the change log with the S-ids each version touched."""
    return plugin('docs').render('spec', spec_data(s, key, ver, log, tasks))


def spec_data(s, key, ver, log, tasks=()):
    """formats/spec.json data: the head rows, one {head, body} per section (bodies: _spec_body), the change log rows."""
    s = spec_migrate(s)
    qs, last, parts = spec_questions(s), (log or [{}])[-1], []
    for f, kinds, head, purpose, q in spec_sections(s.get('kind')):
        v = s.get(f)
        if f == 'questions':
            body = '\n'.join(f'- {x}' for x in qs) if qs else 'none — every section answered'
        elif _na(v):
            body = f'n/a — {v["na"]}' if str(v['na']).strip() else f'**Open** ({purpose}): {q} (n/a needs its reason)'
        elif v in (None, '', [], {}):
            body = f'**Open** ({purpose}): {q}'
        else:
            body = _spec_body(f, v, s, key)
        parts.append({'head': head if head.startswith('#') else f'## {head}', 'body': body})
    known = {f for f, *_ in spec_sections(s.get('kind'))} | {'kind', 'title', 'edges'}
    if extra := {k: v for k, v in s.items() if k not in known and v not in (None, '', [], {})}:   # a v1 field this kind has no section for: shown, never lost
        parts.append({'head': '## Carried from the earlier template', 'body': _spec_body('carried', extra, s, key)})
    return {'key': key, 'ver': str(ver), 'title': str(s.get('title', '')), 'info': [['Kind', s.get('kind', '')], ['Status', f'draft · {len(qs)} open question(s)' if qs else 'ready'],
            ['Version', f'v{ver} · {last.get("date", "")} · {last.get("by", "")}'], ['Tasks', ', '.join(tasks) or 'none (standing subject spec)']], 'sections': parts,
            'log': [[f'v{e["v"]}', e.get('date', ''), e.get('by', ''), e.get('what', ''), ', '.join(e.get('ids') or []) or '—'] for e in log]}


def spec_template(kinds=SPEC_KINDS):
    """The blank template per kind (the template doc): each section's heading, purpose and the questions briefy asks."""
    out = ['# Spec template', 'Rendered by `devtools.py spec write`; every section always present: answered, `n/a — <why>` or its open question. '
           'S-ids (S1..Sn, never reused) are cited by test cases, commits, MRs and QA results. Diagrams: Mermaid source kept, an image rendered.']
    for k in kinds:
        out.append(f'## Kind: {k}')
        for f, _, head, purpose, q in spec_sections(k):
            parts = ', '.join(SPEC_PARTS.get(f, ()))
            out.append(f'{"#" * (head.count("#") + 1) if head.startswith("#") else "###"} {head.lstrip("# ")}\n\n*{purpose}* · key: {f}' + (f' · parts: {parts}' if parts else '')
                       + (f'\n\nAsk: {q}' if q else ''))
        out.append('### Change log\n\n*version, date, by, what changed and why, S-ids touched*')
    return '\n\n'.join(out) + '\n'


def spec_link(tid, rec=None):
    """{'spec': link text} for a task's description links block: '[open](url) · v<n>' (+ the S-ids its last change touched)."""
    rec = rec or spec_rec(tid)
    if not rec.get('url') or rec.get('retired'):   # a retired spec: its Spec line goes
        return {}
    ids = (rec.get('log') or [{}])[-1].get('retest') or []   # S-ids of built work this version changed
    u = f'[open]({rec["url"]})' if re.match(r'https?://\S+$', rec['url']) else rec['url']
    return {'spec': f'{u} · v{rec.get("version")}' + (f' (changed {", ".join(ids)}: retest)' if ids else '')}


def task_doc_links(tid):
    """Every published doc link of a task (process.docs) for links_block: a new links block never drops another doc's line."""
    return {**{d['key']: u for d in docs() if d['key'] != 'spec' and (u := _pub_read(f'{tid}:{d["key"]}').get('url'))}, **spec_link(tid)}


def link_task_spec(tid, rec):
    """The task's Spec line: through its tracker spec (spec-rendered task) or the description's links block; no tracker: skipped."""
    t = task(tid) if TRACKER_TYPE != 'none' else {}
    if 'spec' not in [d['key'] for d in docs()]:
        print(f'WARN [spec] {tid}: process.docs (kit.local.json) has no "spec" doc: the task gets no Spec line (add vocab.json\'s spec entry)', file=sys.stderr)
    try:
        if not t.get('id'):
            raise SystemExit(view_why(t)[:120] or f'tracker.type {TRACKER_TYPE}')
        if (state_read(task_file(tid)) or {}).get('spec') and re.match(r'https?://', rec.get('url') or ''):   # retired: the Spec field emptied
            _tracker('update', tid, '-Spec', json.dumps({'docs': {'spec': '' if rec.get('retired') else rec['url']}}) + '\n')
        elif (new := links_block(t.get('description') or '', task_doc_links(tid))) != (t.get('description') or ''):
            _tracker('describe', tid, new)
    except SystemExit as e:   # the doc is published and recorded; finish writes the Spec line with the testing docs
        print(f'[spec] {tid}: Spec line not written on the tracker ({str(e)[:160]}); finish writes it', file=sys.stderr)


def decision_clash(old, new):
    """Decision ids of new whose stored question differs (a new D2 overwrote the owner's D2)."""
    od = {str(d.get('id')): d.get('question') for d in old.get('decisions') or [] if isinstance(d, dict)}
    return [str(d.get('id')) for d in new.get('decisions') or [] if isinstance(d, dict) and d.get('question') and not d.get('_del') and od.get(str(d.get('id'))) not in (None, '', d['question'])]


def spec_write(key, path, by='', subject=False):
    """Merge a spec JSON into <key>'s spec, bump the version with a change-log line (S-ids touched), publish it (replace: one doc,
    same link), link it on its tasks and mark their changed S-ids for retest -> URL."""
    new, pk = load_spec(path), f'{key}:spec'
    what, rec = str(new.pop('change', '') or ''), _pub_read(pk)
    subject = bool(subject or rec.get('subject'))
    if subject:   # no tracker task to view
        _KEYS.update({key: '', f'name:{key}': ''})
    old = spec_migrate(rec.get('data') or {})
    kd = new.get('kind') or old.get('kind')
    new = {k: v for k, v in spec_migrate({**new, 'kind': kd}).items() if k != 'kind' or 'kind' in new}
    for k, v in list(new.items()):   # an object section merges by part; a None part deletes it
        if k in SPEC_PARTS and isinstance(v, dict) and not _na(v) and isinstance(old.get(k), dict) and not _na(old[k]):
            new[k] = {p: x for p, x in {**old[k], **v}.items() if x is not None}
    if clash := decision_clash(old, new):
        raise SystemExit(f'spec {key} refused: decision {", ".join(clash)} holds another question: a new id, or _del it first. Nothing was written.')
    data = merge_spec(old, new, SPEC_LISTS)
    if gaps := spec_shape(data):
        raise SystemExit(f'spec {key} refused: {"; ".join(gaps)} (devtools.py spec --help). Nothing was written.')
    if data == old:
        print(f'spec {key}: unchanged (v{rec.get("version")})', file=sys.stderr)
        return rec.get('url') or ''
    ver = int(rec.get('version') or 0) + 1
    if ver > 1 and not what:
        raise SystemExit(f'spec {key}: v{ver} needs a "change" line (what changed and why) for its change log. Nothing was written.')
    was = {str(r.get('id')): r for r in old.get('rules') or []}
    ids = [str(r['id']) for r in data.get('rules') or [] if was.get(str(r['id'])) != r]
    log = list(rec.get('log') or []) + [{'v': ver, 'date': time.strftime('%Y-%m-%d'), 'by': by or me_agent() or 'unknown', 'what': what or 'first version', 'ids': ids,
                                         'retest': [i for i in ids if i in was] if rec.get('ready') else []}]
    tasks = list(rec.get('tasks') or ([] if subject else [key]))
    for t in tasks if not subject else ():   # the task index first: publish points its docs.spec at the record
        task_index(t, lambda x: x.__setitem__('specKey', key))
    out = doc_path(key, '-spec.md')
    with open(out, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(render_spec(data, key, ver, log, tasks))
    url = publish(pk, f'{key} Spec — {data["title"]}', out, mode='replace')
    qs = spec_questions(data)
    _pub_update(pk, data=data, version=ver, log=log, tasks=tasks, subject=subject, ready=not qs, retired=None)   # a new version un-retires
    for t in tasks:
        sel = (state_read(task_file(t)) or {}).get('specIds') if subject else None
        mine = [i for i in log[-1]['retest'] if not sel or i in sel]   # a new rule or an answer to a draft is no retest
        if mine:   # built or deployed work on these S-ids is retested; briefy messages the agents (E8)
            task_index(t, lambda x: x.__setitem__('specRetest', {'key': key, 'version': ver, 'ids': mine}))
            print(f'RETEST {t}: {", ".join(mine)} (spec {key} v{ver})')
        link_task_spec(t, _pub_read(pk))
    print(f'spec {key} v{ver} {"ready" if not qs else f"draft, {len(qs)} open (spec questions {key})"}: {url}'
          + (f' · changed {", ".join(ids)}' if ver > 1 and ids else ''), file=sys.stderr)
    return url


def spec_retire(key, reason, by=''):
    """A superseded spec: its doc republished with a SUPERSEDED banner (v+1, change log), its tasks lose the link and the Spec line."""
    pk, rec = f'{key}:spec', _pub_read(f'{key}:spec')
    if not rec.get('data') or not reason:
        raise SystemExit(f'spec retire {key}: {"--reason <why> (e.g. superseded by <task>)" if rec.get("data") else "no spec (spec show " + key + ")"}. Nothing was written.')
    if rec.get('retired'):
        print(f'spec {key}: already retired ({rec["retired"].get("reason")})', file=sys.stderr)
        return rec.get('url') or ''
    ver, tasks, day, who = int(rec.get('version') or 0) + 1, list(rec.get('tasks') or []), time.strftime('%Y-%m-%d'), by or me_agent() or 'unknown'
    log = list(rec.get('log') or []) + [{'v': ver, 'date': day, 'by': who, 'what': f'retired: {reason}', 'ids': [], 'retest': []}]
    out = doc_path(key, '-spec.md')
    with open(out, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(f'**SUPERSEDED** {day}: {reason}. Do not build or test against this spec.\n\n' + render_spec(rec['data'], key, ver, log, tasks))
    url = publish(pk, f'[Superseded] {key} Spec — {rec["data"].get("title")}', out, mode='replace')
    _pub_update(pk, version=ver, log=log, ready=False, retired={'reason': reason, 'date': day, 'by': who})
    for t in dict.fromkeys(tasks + ([] if rec.get('subject') else [key])):
        task_index(t, lambda x: [x.pop(f, None) for f in ('specKey', 'specIds', 'specRetest')] if x.get('specKey') in (key, None) else None)
        link_task_spec(t, _pub_read(pk))   # links_block without the spec: the Spec line goes
    print(f'spec {key} retired (v{ver}, {len(tasks)} task(s) unlinked): {url}', file=sys.stderr)
    return url


def spec_trace_gaps(tid):
    """The S-ids of a task's spec (own, or a linked subject's: the ids the link names) that no check or case cites, counted across the
    tasks sharing the spec (its record's tasks); on the spec's own task an S-id a linked task names (spec link --ids) is that task's to prove."""
    want, key, ts, sibs = spec_wanted(tid)
    cited = {str(v) for o in [ts] + sibs for k in ('checks', 'cases') for x in (o.get('cases') or {}).get(k) or [] for v in _as_list(x.get('spec'))}
    return [i for i in want if i not in cited and f'{key}:{i}' not in cited]


def spec_wanted(tid):
    """-> (the S-ids this task must prove, spec key, task state, sibling states); no live spec: no ids."""
    rec, ts = spec_rec(tid), state_read(task_file(tid)) or {}
    key = (rec.get('key') or '').rpartition(':')[0]
    if not rec.get('data') or rec.get('retired'):
        return [], key, ts, []
    sibs = [state_read(task_file(t)) or {} for t in dict.fromkeys(rec.get('tasks') or []) if t != tid]
    theirs = {str(i) for o in sibs for i in o.get('specIds') or []} if key == tid else set()
    want = [str(r['id']) for r in rec['data'].get('rules') or [] if r.get('status') != 'removed' and str(r['id']) not in theirs]
    return [i for i in want if key == tid or not ts.get('specIds') or i in ts['specIds']], key, ts, sibs


SPEC_RULE_STATES = ('as-written', 'different', 'missing')
NO_RULE = r'(?i)\bwaive|\boutside\b|\bscope\b|\b(start|launch|merge|deploy|close)\b|not tested'   # asks that change no spec rule
def _owner_crew():
    from bossy.lib.kit_admin import crew_rx   # the one crew list (kit.example.json _manifest.agents)
    return crew_rx(rule=True)


def _owner_decision(i):
    """An answered decision of a person: the id a builder cites for a rule that is not as written."""
    from _kit.status import read_json_files
    d = next((x for x in read_json_files(kit_path('decisions')) if str(x.get('id')) == str(i)), None) if i else None
    return bool(d and d.get('status') == 'answered' and d.get('kind') != 'envfix' and not re.match(_owner_crew(), str(d.get('by') or '')))


def spec_decision_gaps(tid):
    """Answered owner decisions of the task (no gate, plan or other: the gate words merge, deploy, scope, proof... change no rule) that its spec's change
    log never names, and no `decide nospec` reason: the spec still holds the old rule (bossy E8)."""
    from _kit.status import read_json_files
    rec = spec_rec(tid)
    if not rec.get('data') or rec.get('retired'):
        return []
    lg = rec.get('log') or []
    log, first = ' '.join(str(e.get('what')) for e in lg) + json.dumps(rec['data']), str((lg or [{}])[0].get('date') or '')   # an id the spec text names is covered too
    ds = read_json_files(kit_path('decisions'))
    gone = {str(i) for d in ds for i in d.get('supersedes') or []}
    return [f'decision {d["id"]} ("{str(d.get("answer"))[:50]}") is in no spec change line: spec write with a "change" naming {d["id"]}, or decide nospec -Id {d["id"]} -Rationale <why>'
            for d in ds if d.get('id') and d.get('status') == 'answered' and d.get('gate') in (None, '', 'plan', 'other') and d.get('kind') != 'envfix'
            and str(d.get('task') or d.get('item') or '').lower() == str(tid).lower() and d.get('source') != 'rule' and not d.get('noSpecChange') and str(d['id']) not in log
            and str(d['id']) not in gone and not re.match(_owner_crew(), str(d.get('by') or '')) and str(d.get('answeredAt') or '')[:10] >= first
            and (d.get('gate') == 'other' or not re.search(NO_RULE, str(d.get('ask') or d.get('question') or '')))]   # a product question holding a NO_RULE word needs -Gate other


def spec_rule_gaps(tid, c):
    """The builder's rule list (cases spec `specRules`: id, state as-written|different|missing, where file:line, test, decision) against the spec's S-ids;
    only a goals doc first written after this gate landed (`specRulesOn`, set by cases add) is judged: a live run is never refused mid-run."""
    if not (c or {}).get('specRulesOn'):
        return []
    have = {str(x.get('id')): x for x in c.get('specRules') or [] if isinstance(x, dict)}
    out = spec_decision_gaps(tid)
    want, _key, _ts, sibs = spec_wanted(tid)
    theirs = {str(x.get('id')) for o in sibs for x in (o.get('cases') or {}).get('specRules') or [] if isinstance(x, dict) and x.get('state') in SPEC_RULE_STATES}
    for i in want:
        x = have.get(i)
        if not x and i in theirs:   # a sibling's own gate judges its entry
            continue
        if not x:
            out.append(f'spec rule {i}: not in specRules (cases add: id, state {"|".join(SPEC_RULE_STATES)}, where file:line, test)')
        elif x.get('state') not in SPEC_RULE_STATES:
            out.append(f'spec rule {i}: state {x.get("state")!r} is none of {"|".join(SPEC_RULE_STATES)}')
        elif x['state'] != 'as-written' and not _owner_decision(x.get('decision')):
            out.append(f'spec rule {i}: {x["state"]} with no answered owner decision (bossy.py decide ask, then "decision": "<its id>")')
        elif x['state'] == 'as-written' and not x.get('where'):
            out.append(f'spec rule {i}: as-written with no where (file:line of the code)')
    return out




RENDERERS = {'mr-title': render_title, 'mr-body': render_mr_body, 'commit': render_commit, 'final-report': render_report, 'retro': render_retro, 'wave-brief': render_wave_brief}   # devtools.py render <kind> <spec.json>; mr --spec


def _damaged_path(v, at=''):
    """The first field holding a drive path whose \\n, \\t ... were read as control characters ('' = none)."""
    if isinstance(v, str):
        return at if re.search(r'(?<!\w)[A-Za-z]:(?:[\b\f\r\t][\w.-]+(?:[\\/\b\f\n\r\t]|$)|\n[\w.-]+[\\/\b\f\t])', v) else ''
    kids = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ()
    return next((b for k, x in kids if (b := _damaged_path(x, f'{at}.{k}' if at else str(k)))), '')


def load_spec(src):
    """A spec: a JSON file path or the JSON itself (starts with '{'); a Windows path's lone backslash (D:\\x) is kept, not an error."""
    if str(src).lstrip().startswith('{'):
        text = src
    elif not os.path.isfile(src):
        print(f'no such spec file {src} (pass a file path or inline JSON)', file=sys.stderr)
        raise SystemExit(2)   # a usage error, not a traceback
    else:
        text = open(src, encoding='utf-8-sig').read()
    try:
        spec = json.loads(text)
        if bad := _damaged_path(spec):
            print(f'spec field {bad}: a Windows path lost its backslashes: write them doubled (\\\\) or as /', file=sys.stderr)
            raise SystemExit(2)
        return spec
    except json.JSONDecodeError as e:   # retro 1549: retro.json with raw Windows paths failed render retro
        if 'escape' not in str(e):
            raise
        return json.loads(re.sub(r'\\(["\\/]|u[0-9a-fA-F]{4})|\\', lambda m: m.group(0) if m.group(1) else '\\\\', text))   # \t \n \b in a path stay text


def spec_text(path, kind, task='', add=None):
    """A spec file rendered as kind (refused on gaps); task fills the spec's task when it has none; add: keys the caller knows."""
    s = {**load_spec(path), **(add or {})}
    s = {'task': task, **s} if task else s
    if gaps := spec_gaps(s, kind):
        raise SystemExit(f'{kind} spec refused: missing {", ".join(gaps)} (templates.md "MR spec")')
    return RENDERERS[kind](s)
