# devtools_publish.py: devtools.py docs, publish and testing-doc quality sections (report adapters, publish rounds, QUALITY checks).
# Usage: devtools.py runs it in its own namespace (_part('publish')): devtools' names are its names; never imported or run alone.
# The verbs: devtools.py doc / evidence / publish / quality. Exit codes: none (devtools.py's).
# Sections: L9-335 docs · L338-682 publish · L685-1043 testing-doc quality (owner 2026-12-10)

import csv, functools, hashlib, itertools   # beside devtools' own


# ---- docs: make_doc / make_evidence -> ADAPTERS['report'][reports.type]
_q = lambda s: subprocess.list2cmdline([str(s)]) if os.name == 'nt' else __import__('shlex').quote(str(s))


def keep_doc(title, path, keep=None, url=None):
    """Copy into keep (default <runtime>/work/docs); already there: in place; url = the kept file of an earlier publish."""
    if keep and os.path.abspath(keep) == os.path.dirname(os.path.abspath(path)):
        return path
    slug = re.sub(r'[^A-Za-z0-9]+', '-', title).strip('-')[:80] or 'doc'
    dst = url if url and not re.match(r'https?://', url) and os.path.splitext(url)[1] == os.path.splitext(path)[1] else \
        os.path.join(keep or kit_path('docs', create=True), slug + os.path.splitext(path)[1])
    if os.path.abspath(dst) != os.path.abspath(path):
        shutil.copyfile(path, dst)
    return dst


def kept_evidence(a):
    """Evidence of a kept doc (markdown, html, pdf): copied to <keep or docs>/<name>/, the folder reused by key; links = file URIs
    (the kept doc, its HTML and the printed PDF open them)."""
    from pathlib import Path
    d = a['folder'] if a.get('folder') and os.path.isdir(a['folder']) else os.path.join(
        a['parent'] if a.get('parent') and os.path.isdir(a['parent']) else kit_path('docs', create=True),
        re.sub(r'[^A-Za-z0-9]+', '-', a['name']).strip('-')[:80] or 'evidence')
    d = os.path.abspath(d)   # a file URI needs an absolute path
    os.makedirs(d, exist_ok=True)
    out = {}
    for p in a['files']:   # a file not copied is left out (the caller warns)
        dst = os.path.join(d, os.path.basename(p))
        try:
            if os.path.abspath(dst) != os.path.abspath(p):
                shutil.copyfile(p, dst)
        except OSError as e:
            print(f'evidence: {os.path.basename(p)} not kept: {e}', file=sys.stderr)
            continue
        out[os.path.basename(p)] = {'src': Path(dst).as_uri(), 'link': Path(dst).as_uri()}
    return {'folderId': d, 'folderLink': Path(d).as_uri(), 'label': 'docs folder', 'files': out}


def _cells(row):
    """A Markdown table row's cells; empty ones kept (a fresh human doc's Result / Evidence)."""
    r = row.strip()
    r = r[1:] if r.startswith('|') else r
    return [c.strip() for c in re.split(r'(?<!\\)\|', r[:-1] if r.endswith('|') and not r.endswith('\\|') else r)]   # \| stays inside its cell


# inline styles only: Google Docs' HTML import keeps just span / cell styles and header widths
CODE_CSS = "font-family:'Roboto Mono';font-size:9pt;background-color:#f1f3f4"
CELL_CSS = 'vertical-align:top;padding:4pt'
HEAD_CSS = CELL_CSS + ';background-color:#e8eaed'
COL_ROLES = ((30, r'screenshot|ui steps'), (12, r'extra evidence'), (20, r'expected on screen'),   # the human doc: the screenshot readable
             (5, r'#|no\.?|id|round'), (10, r'type|result|status|date|verdict|retest'), (20, r'evidence|links?|fix commit|bugs found'),
             (25, r'expected|observed|pass rule|saw|why|value'), (40, r'steps?\b.*|check|goal|how checked|what.*|cases run|item|setting'))


def col_widths(headers):
    """Column widths in % by header role (# 5, Step 40, Expected 25, Result 10, Evidence 20; human doc: UI steps 30, Expected on
    screen 20, Screenshot 30, Extra evidence 12; others share the rest); None: no known role."""
    w = [next((p for p, rx in COL_ROLES if re.fullmatch(rx, re.sub(r'[*_`]', '', h).strip().lower())), 0) for h in headers]
    if not any(w):
        return None
    w = [x or max(10, (100 - sum(w)) // max(1, w.count(0))) for x in w]
    return [round(x * 100 / sum(w), 1) for x in w]


PAGE_PT = 468   # Google Doc text width (8.5 in page, 1 in margins)


def cell_img_px(pct):
    """Widest image (px) that fits a cell of pct % of the page: the cell's width less its 4 pt padding each side, less a border px."""
    return max(40, int((pct * PAGE_PT / 100 - 8) * 4 / 3) - 2)


def full_link(src):
    """The full-size view of an image src: a Drive file's /file/d/<id>/view, any other src itself."""
    m = re.search(r'drive\.google\.com/(?:uc|open|thumbnail)\?(?:[^"\s]*&(?:amp;)?)?id=([\w-]+)|drive\.google\.com/file/d/([\w-]+)|googleusercontent\.com/d/([\w-]+)', src)
    return f'https://drive.google.com/file/d/{m[1] or m[2] or m[3]}/view' if m else src


def md_to_html(md, title=''):
    """Dependency-free Markdown -> HTML for `doc` (gws uploads Markdown as plain text): headings, tables (bold shaded header,
    widths by role, an image fits its cell with an "open full" link), lists, emphasis, code, links, images, rules."""

    def img(m, cap):
        w = min(600, int(m[3] or m[4] or 600))   # default and cap 600 px (the page width)
        if not cap:
            return f'<p><img src="{m[2]}" width="{w}"><br><i>{m[1]}</i></p>'
        return f'<p><img src="{m[2]}" width="{min(w, cap)}"><br><i>{m[1]}</i><br><a href="{full_link(m[2])}"{new_tab(full_link(m[2]))}>open full</a></p>'

    new_tab = lambda u: ' target="_blank" rel="noopener"' if re.match(r'https?://', u) else ''   # ui-check: a web link never replaces the doc

    def inline(t, cap=None):
        t = html.escape(t, quote=False).replace('&lt;br&gt;', '<br>')   # a line break inside a table cell (evidence previews)
        code = []   # code spans set aside: emphasis and link rules never touch them
        t = re.sub(r'`([^`]+)`', lambda m: code.append(m[1]) or f'\0{len(code) - 1}\0', t)
        t = re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', t)
        t = re.sub(r'(?<![\w*])\*([^*\n]+)\*(?![\w*])', r'<i>\1</i>', t)
        # images before links: ![alt](url "width px"); in a cell: cell-fit, stacked, each linked
        t = re.sub(r'!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;(\d+)&quot;|\s+"(\d+)")?\)', lambda m: img(m, cap), t)
        t = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', lambda m: f'<a href="{m[2]}"{new_tab(m[2])}>{m[1]}</a>', t)
        return re.sub(r'\0(\d+)\0', lambda m: f'<span style="{CODE_CSS}">{code[int(m[1])]}</span>', t)

    out, lines, i, lst = [], md.splitlines(), 0, None
    def close():
        nonlocal lst
        if lst:
            out.append(f'</{lst}>')
            lst = None
    while i < len(lines):
        l = lines[i]
        if l.strip().startswith('```'):
            close(); j = i + 1
            while j < len(lines) and not lines[j].strip().startswith('```'):
                j += 1
            out.append(f'<pre style="{CODE_CSS}">' + html.escape('\n'.join(lines[i + 1:j])) + '</pre>'); i = j + 1; continue
        if l.startswith('|') and i + 1 < len(lines) and re.match(r'^\|[\s:|-]+\|?\s*$', lines[i + 1]):
            close(); head = _cells(l); cw = col_widths(head) or [None] * len(head)
            caps = [cell_img_px(w or 100 / len(head)) for w in cw]   # no known role: the renderer shares the width evenly
            rows = ['<tr>' + ''.join(f'<th style="{HEAD_CSS}{f";width:{w}%" if w else ""}"><b>{inline(c)}</b></th>' for c, w in zip(head, cw)) + '</tr>']
            i += 2
            while i < len(lines) and lines[i].startswith('|'):
                rows.append('<tr>' + ''.join(f'<td data-l="{html.escape(re.sub(r"[*`]", "", head[j]) if j < len(head) else "", quote=True)}" style="{CELL_CSS}">{inline(c.replace(chr(92) + "|", "|"), caps[j] if j < len(caps) else caps[-1])}</td>'
                                             for j, c in enumerate(_cells(lines[i]))) + '</tr>'); i += 1
            out.append(f'<table border="1" style="border-collapse:collapse{";width:100%" if any(cw) else ""}">' + ''.join(rows) + '</table>'); continue
        m = re.match(r'^(#{1,6})\s+(.*)$', l)
        if m:
            close(); n = len(m.group(1)); out.append(f'<h{n}>{inline(m.group(2))}</h{n}>'); i += 1; continue
        m = re.match(r'^\s*([-*+]|\d+[.)])\s+(.*)$', l)
        if m:
            kind = 'ol' if m.group(1)[0].isdigit() else 'ul'
            if lst != kind:
                close(); out.append(f'<{kind}>'); lst = kind
            out.append(f'<li>{inline(m.group(2))}</li>'); i += 1; continue
        close()
        if re.match(r'^\s*([-*_])(\s*\1){2,}\s*$', l):
            out.append('<hr>')
        elif l.strip():
            out.append(f'<p>{inline(l)}</p>')
        i += 1
    close()
    # a phone (390 px): each row stacks, a cell under its column name
    narrow = ('<style>@media (max-width:640px){table,tbody,tr,td{display:block;width:auto!important}td{overflow-wrap:anywhere}tr:first-child{display:none}'
              'td::before{content:attr(data-l);display:block;font-weight:bold}}</style>')
    return f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>{narrow}</head><body>' + '\n'.join(out) + '</body></html>'


def _html_of(a):
    """a's file as HTML (Markdown -> <name>.doc.html)."""
    p = a['path']
    if not p.lower().endswith(('.md', '.markdown')):
        return p
    conv = os.path.splitext(p)[0] + '.doc.html'
    with open(p, encoding='utf-8') as fh, open(conv, 'w', encoding='utf-8') as out:
        out.write(md_to_html(fh.read(), a['title']))
    return conv


def _going(what, scope=''):
    """stops.acting for a doc or evidence of <scope> (a task or run), else of the caller's run: refused while the owner's stop covers it."""
    return stops.acting(what, task=scope, run=[scope, os.environ.get('KIT_RUN')] if scope else None)


def make_doc(title, path, parent=None, url=None, tags=(), old_tags=(), **more):
    """Publish via reports.type -> URL or kept path; parent: a remote id or folder; url: an earlier publish, updated in place
    where the adapter can; tags: its task's (a 'tags' adapter sets them natively)."""
    ad = ADAPTERS['report'].get(REPORT_TYPE) or no_report_adapter()
    keep = parent if parent and os.path.isdir(parent) else None
    return ad['publish']({'title': title, 'path': path, 'parent': None if keep else parent, 'keep': keep, 'url': url, 'tags': list(tags), 'oldTags': list(old_tags), **more})


def doc_tags(tid):
    """A doc's tags = its task's (task index, else from its kit key): specs, testing docs, QA reports filter like tasks (owner 2026-11-24)."""
    if not (tid and naming_on()):
        return []
    have, k = (state_read(task_file(tid)) or {}).get('tags') or [], task_key(tid)
    try:
        return list(have) or (naming().tags({'key': k}, [])['tags'] if k else [])
    except ValueError:
        return list(have)


def with_tags(text, ext, tags):
    """The 'Tags: a, b' line under the title (Markdown) or first in the body (HTML), an older one replaced: every doc store shows it."""
    line = 'Tags: ' + ', '.join(tags)
    if ext == '.html':
        t = re.sub(r'<p>Tags: [^<]*</p>', '', text)
        return t if not tags else t.replace('<body>', f'<body><p>{html.escape(line)}</p>', 1) if '<body>' in t else f'<p>{html.escape(line)}</p>' + t
    t = re.sub(r'(?m)^Tags: .*\n\n?', '', text)
    m = re.match(r'# .*\n', t)
    return t if not tags else t[:m.end()] + f'\n{line}\n' + t[m.end():] if m else f'{line}\n\n' + t


def _json_line(t, ascii_=False):
    """One JSON value cleaned and still JSON on one line; any other text by the text rules."""
    try:
        j = json.loads(t)
    except ValueError:
        return klog.redact(t)
    return t if not isinstance(j, (dict, list)) or (m := klog.redact(j)) == j else json.dumps(m, ensure_ascii=ascii_)


def _csv(t):
    """Cell by cell, a column by its header: a mask never takes the next cell."""
    head = t.split('\n', 1)[0]
    sep = max(',;\t', key=head.count)
    try:
        rows = list(csv.reader(io.StringIO(t, newline=''), delimiter=sep))
    except csv.Error:
        return klog.redact(t)
    names = rows[0] if rows else []
    new = [[_json_line(c) if not i or c[:1] in '{[' else klog.redact({h.strip(): c})[h.strip()] for h, c in itertools.zip_longest(names, r[:max(len(names), len(r))], fillvalue='')][:len(r)]
           for i, r in enumerate(rows)]
    if new == rows:
        return t
    out = io.StringIO()
    csv.writer(out, delimiter=sep, lineterminator='\r\n' if '\r\n' in t else '\n').writerows(new)
    return out.getvalue()


_ATTR = re.compile(r'''([\w:.-]+)(\s*=\s*)("[^"]*"|'[^']*')''')


@functools.lru_cache(4096)
def _tag(t):
    """The attributes of one tag, each inside its own quotes; value= of a password field by its name, id or type."""
    at = {m.group(1): m.group(3)[1:-1] for m in _ATTR.finditer(t)}
    new = klog.redact(at)
    if at.get('type', '').lower() == 'password' and at.get('value'):
        new['value'] = '[redacted]'
    return t if new == at else _ATTR.sub(lambda m: f'{m.group(1)}{m.group(2)}{m.group(3)[0]}{new[m.group(1)]}{m.group(3)[0]}', t)


def _markup(t):
    """HTML and XML piece by piece: a mask never takes a tag. A text is named by its element (<password>X) or by the label before it (Password:, <th>token</th><td>X)."""
    out, tag, label = [], '', ''
    for x in re.split(r'(<!--(?:.*?-->|.*)|<[A-Za-z/!?](?:[^<>"\']|"[^"]*"|\'[^\']*\')*>)', t, flags=re.S):
        if x[:1] == '<' and x[-1:] == '>':
            tag = (re.match(r'<([\w:.-]+)', x) or ['', ''])[1].split(':')[-1]
            out.append(_tag(x))
            continue
        q = '&quot;' in x
        s = x.replace('&quot;', '"') if q else x
        b = s.strip()
        name = tag if tag and tag.lower() not in ('input', 'label') else ''
        if b and label and (label[-1] == ':' or tag.lower() in ('td', 'dd')):
            name = label.rstrip(': ')
        n = klog.redact(s)
        if b and name and n == s and klog.redact({name: b})[name] != b:
            n = s.replace(b, '[redacted]')
        out.append(x if n == s else n.replace('"', '&quot;') if q else n)
        if b:
            label = b if re.fullmatch(r'[\w -]{2,40}:?', b) else ''
    return ''.join(out)


def clean_text(t, ext, ascii_=False):
    """Text evidence with its secrets hidden, by its file ending: rows stay rows, tags stay tags."""
    if ext in ('jsonl', 'ndjson'):
        return ''.join(x if not x.strip() else _json_line(x, ascii_) for x in re.split(r'(\r?\n)', t))
    if ext == 'csv':
        return _csv(t)
    if ext in ('html', 'htm', 'xml'):
        return _markup(t)
    return klog.redact(t)


def redact_files(files):
    """Text evidence masked in place before upload (retro: a saved request body with a test password reached Drive)."""
    for f in [f for f in files if re.search(r'\.(jsonl?|ndjson|har|txt|log|csv|html?|md|xml|ya?ml)$', str(f), re.I) and os.path.isfile(f)]:
        with open(f, 'rb') as fh:
            b = fh.read()
        enc = 'utf-16' if b[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig'   # a Windows shell's > writes UTF-16
        try:
            t = b.decode(enc)
        except UnicodeDecodeError:   # another code page: latin-1 keeps every byte
            enc, t = 'latin-1', b.decode('latin-1')
        ext = os.path.splitext(str(f))[1][1:].lower()
        try:
            j = json.loads(t) if ext in ('json', 'har') else None
        except ValueError:
            j = None
        n = clean_text(t, ext, enc == 'latin-1') if j is None else t if (m := klog.redact(j)) == j else json.dumps(m, indent=2, ensure_ascii=enc == 'latin-1')
        if n != t:
            new = n.encode('utf-8' if enc == 'utf-8-sig' else enc)
            with open(f, 'wb') as fh:
                fh.write(new)
            print(f'[evidence] {os.path.basename(f)}: secrets redacted before upload', file=sys.stderr)


def make_evidence(name, files, folder=None, parent=None, key=None, dry=False):
    """Host evidence files -> {folderId, folderLink, label, files}; {} = they stay in the run folder; key: reuse its folder.
    Store (kitlib/crafty/parity.json): reports.evidence report (default: the report host) | local | command (reports.evidenceCommand).
    dry: the store resolved and the files checked, nothing redacted or uploaded; links are dry-run:<path>."""
    st = str(RCFG.get('evidence') or 'report').lower()
    ad = ADAPTERS['report'].get(REPORT_TYPE)
    if ad is None and st == 'report':   # evidence stays in the run folder; say why once
        print(f'reports.type {REPORT_TYPE}: no such report adapter, evidence stays in the run folder', file=sys.stderr)
    fn = {'local': None, 'command': _evidence_command}.get(st, (ad or {}).get('evidence'))
    if not fn:
        return {}
    nm = [os.path.basename(f).lower() for f in {os.path.normcase(os.path.abspath(f)) for f in files}]
    if dup := sorted({x for x in nm if nm.count(x) > 1}):
        raise SystemExit(f'evidence: {", ".join(dup)} given from more than one folder: links go by file name, rename them. Nothing was uploaded.')
    if dry:
        miss = [f for f in files if not os.path.isfile(f)]
        if miss:
            raise SystemExit(f'devtools.py evidence --dry-run: no such file {miss[0]}')
        return {'dryRun': True, 'store': st, 'type': REPORT_TYPE, 'label': name, 'folderId': folder or (_pub_read(key) if key else {}).get('folderId'),
                'files': {os.path.basename(f): {'link': f'dry-run:{f}'} for f in files}}
    redact_files(files)
    rec, sums, kept, there = _pub_read(key) if key else {}, {}, {}, {}
    if key and st == 'report':   # a repeat after one failed upload: only what is new or changed
        for f in files:
            with open(f, 'rb') as fh:
                sums[os.path.basename(f)] = hashlib.file_digest(fh, 'sha256').hexdigest()
        there = rec.get('files') or {} if (folder or rec.get('folderId')) == rec.get('folderId') else {}
        kept = {n: there[n]['file'] for n, x in sums.items() if (there.get(n) or {}).get('sha') == x}
    left = [f for f in files if os.path.basename(f) not in kept]
    with _going(f'evidence {name}', (key or '').rpartition(':')[0]):
        out = fn({'name': name, 'files': left, 'folder': folder or rec.get('folderId'), 'parent': parent})
    if key and out.get('folderId'):
        there = there if out['folderId'] == rec.get('folderId') else {}   # another folder holds none of them
        new = {n: {'sha': sums[n], 'file': v} for n, v in (out.get('files') or {}).items() if n in sums and v.get('id')}   # an id: a hosted file, not a local copy
        out['files'] = {**kept, **(out.get('files') or {})}
        _pub_update(key, folderId=out['folderId'], folderLink=out.get('folderLink') or rec.get('folderLink'),
                    **({'files': {**there, **new}} if new or there != (rec.get('files') or {}) else {}))
        out['folderLink'] = out.get('folderLink') or rec.get('folderLink')
    return out


# ---- publish: one artefact per key (<task or run>:<kind>), same link every round; .state/published/
PUB_KINDS = {'testing-doc': 'append', 'testing-ai': 'append', 'qa-report': 'append'}   # other kinds: replace
GOALS_MARK = re.compile(r'(?m)^#{1,2} (Testing goals\b|Goals \(what must be true\))')   # templates.md "Testing goals"
CHECKS_TABLE = re.compile(r'(?im)^\|\s*#\s*\|\s*(UI steps\s*\|\s*Expected on screen\s*\|\s*Screenshot\s*\|\s*Extra evidence\s*\|\s*Result|Steps\s*\|\s*Expected\s*\|\s*Result\s*\|\s*Evidence)\s*\|')   # "Human testing doc" (positive cases; the 5-column form: docs before 2026-11-20)
HUMAN_HEAD = ['#', 'UI steps', 'Expected on screen', 'Screenshot', 'Extra evidence', 'Result']
# a human check names what a person clicks and sees, never an endpoint (owner 2026-11-20)
API_WORDS = re.compile(r'(?i)\bcurl\b|/api/|\bpayload\b|\brequest body\b|\bpostman\b|\bswagger\b|\b(call|calls|send|sends|hit|invoke)\b[^.|]{0,25}\bAPI\b'
                       r'|(?-i:\b(GET|POST|PUT|PATCH|DELETE)(\s+/(?=[\w{:.-])|\s+request\b))')
EV_LABEL = re.compile(r'\s*((?:\*\*[^*]+\*\*\s*)+(?:[A-Z][A-Z _]*(?:\([^)]*\))?:)?\s*)')   # '**V1** PASS: ' / '**stg** ' before a check's evidence
IMG_MD = re.compile(r'!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>')
AI_TABLE = re.compile(r'(?im)^\|\s*#\s*\|\s*Type\s*\|\s*Steps\s*/\s*API call[^|]*\|\s*Expected\s*\|\s*Result\s*\|\s*Evidence\s*\|')   # "Testing doc (AI)"
ROUNDS_TABLE = re.compile(r'(?im)^\|\s*Round\s*\|\s*Date\s*\|\s*Cases run\s*\|\s*Result\s*\|\s*Bugs found\s*\|\s*Fix commit\s*\|\s*Retest\s*\|[^\n]*\n\|[-:| ]+\|[ \t]*\n?((?:\|[^\n]*\n?)*)')   # its loop history


def _pub_file(key):
    return os.path.join(kit_path('published', create=True), re.sub(r'[^\w.-]+', '_', key) + '.json')


def _pub_read(key):
    for n in range(20):   # a scanner can hold the file for a moment; {} for one that exists would drop its rounds at the next write
        try:
            with open(_pub_file(key), encoding='utf-8') as fh:
                return json.load(fh)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            if n == 19:
                raise SystemExit(f'{_pub_file(key)} is not readable ({e}): nothing was written')
            time.sleep(0.1)


def _pub_write(key, rec):
    """The key's record (bodies, rounds); a task doc kind also points the task index (.state/tasks/<id>.json docs.<kind>) at it."""
    rec = state_write(_pub_file(key), rec)
    scope, _, kind = key.rpartition(':')
    tasks = kit_path('tasks')
    if scope and (kind in ('testing-doc', 'testing-ai') or os.path.isfile(os.path.join(tasks, re.sub(r'[^\w.-]', '_', scope) + '.json'))):
        try:
            task_index(scope, lambda x: x['docs'].__setitem__(kind, {k: rec.get(k) for k in ('key', 'url', 'type', 'title', 'updated')}), tasks)
        except Exception as e:   # the doc is published; only its pointer is missing
            print(f'[publish] {key}: task index not updated: {e}', file=sys.stderr)


def _pub_update(key, **fields):
    """Merge fields into a key's record under its lock (publish holds the same lock for a whole round)."""
    with locked(_pub_file(key)):
        _pub_write(key, {**_pub_read(key), 'key': key, **fields, 'updated': time.strftime('%Y-%m-%d %H:%M')})


def _at_time(step):
    """`at` as an instant (text order put +05:30 after newer Z); bad = oldest."""
    try:
        return datetime.fromisoformat(str(step.get('at', '')).replace('Z', '+00:00')).astimezone()
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def local_pass(task):
    """Newest `crafty.py checkpoint -Step loop -Item <task>` evidence of any agent: (True|False|None, evidence), the step in .last;
    an item sharing a tracked MR with the task counts (retro 1124)."""
    from crafty.lib.checkpoint import loop_passed, newest_loop
    local_pass.last = last = newest_loop(task, read_tracking().get('tasks') or {}, kit_path('agents'))
    return (loop_passed(last), str(last.get('evidence', ''))) if last else (None, '')


def loop_gate(where, ev='', tid=''):
    """A missing local loop PASS refuses only under steps.dev.local block; warn prints, off passes (every route:
    finish, doc publish, merge, /buildy; owner 2026-12-15 "no local testing unless i say")."""
    from crafty.lib.process_gates import repo_step
    pol = str(step('steps.dev.local', CFG) or 'block')
    for m in ((read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs') or []:   # a repo's own counts where stricter
        pol = repo_step('steps.dev.local', str(m).split('!')[0], CFG, pol)
    if pol == 'warn':
        print(f'[{where}] WARN (steps.dev.local warn): local loop {ev[:60] or "not recorded"}, not PASS', file=sys.stderr)
    return pol == 'block'


def _demote(md):
    """A round's Markdown under a '## Round' heading: its H1 dropped, every other heading one level down."""
    return re.sub(r'(?m)^(#{1,5}) ', r'#\1 ', re.sub(r'\A\s*# [^\n]*\n', '', md))


def _body_of(h):
    m = re.search(r'(?is)<body[^>]*>(.*)</body>', h)
    return m.group(1) if m else h


def _table_rows(md, cells=None, full=False, bad=None):
    """Rows of each table with '#', 'Result', 'Evidence' (or 'Screenshot' + 'Extra evidence'): [(id, result, evidence)] (full: + other
    cells); cells {id: {result, evidence}} -> the Markdown filled (images -> Screenshot, rest -> Extra evidence); bad: gets the rows with another cell count. -> (rows, md)"""
    out, rows, cols = [], [], None
    one = lambda v: re.sub(r'\s*\n\s*', ' ', str(v or '')).replace('|', '\\|')   # a newline would end the row
    for line in md.split('\n'):
        c = _cells(line) if line.lstrip().startswith('|') else None
        low = [x.lower() for x in c] if c else []
        if c and '#' in low and 'result' in low and ('evidence' in low or 'screenshot' in low):
            cols = {n: i for i, n in enumerate(low)}
            evc = [cols[n] for n in ('evidence', 'screenshot', 'extra evidence') if n in cols]
        elif c and cols and not re.fullmatch(r'[\s|:-]+', line) and len(c) == len(cols):
            rows.append((c[cols['#']], c[cols['result']], ' '.join(c[j] for j in evc if c[j])) + ((' | '.join(x for j, x in enumerate(c) if j not in [cols['#'], cols['result']] + evc),) if full else ()))
            if cells and c[cols['#']] in cells:
                ev = str(cells[c[cols['#']]].get('evidence') or '')
                c[cols['result']] = one(cells[c[cols['#']]].get('result'))
                if 'evidence' in cols:
                    c[cols['evidence']] = one(ev)
                else:
                    segs = [(m.group(1) if (m := EV_LABEL.match(s)) else '', s) for s in ev.split('<br>')]   # one segment per check / env
                    c[cols['screenshot']] = one('<br>'.join(lb + ' '.join(im) for lb, s in segs if (im := IMG_MD.findall(s))))
                    if 'extra evidence' in cols:
                        c[cols['extra evidence']] = one('<br>'.join(r for lb, s in segs if (r := re.sub(r'\s{2,}', ' ', IMG_MD.sub('', s)).strip()) and r != lb.strip()))
                line = '| ' + ' | '.join(c) + ' |'
        elif not c:
            cols = None
        elif cols and bad is not None and not re.fullmatch(r'[\s|:-]+', line):
            bad.append(line.strip())
        out.append(line)
    return rows, '\n'.join(out)


def _refs(c):
    """The human-doc rows a run check covers: its `case` (ids), else its screen's leading row id ('T1 Bulk ...')."""
    r = c.get('case') if isinstance(c, dict) else None
    if r:
        return [x for x in (r if isinstance(r, list) else re.split(r'[\s,;]+', str(r))) if x]
    m = re.match(r'\s*([A-Za-z]*\d+[a-z]?)\b', str((c or {}).get('screen') or '')) if isinstance(c, dict) else None
    return [m.group(1)] if m else []


def _row_cells(md, cells):
    """A run's cells {check id: {result, evidence, case, screen, why}} -> cells per human-doc row id (+ ids, why): the row's own check,
    else every check that covers it (_refs) in one cell: FAIL > NOT TESTED > PENDING > PASS (out-of-scope ones count only alone)."""
    out, nat = {}, lambda x: [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', x[0])]
    for rid, *_ in _table_rows(md)[0]:
        by = sorted(((cid, c) for cid, c in cells.items() if cid == rid or rid in _refs(c)), key=nat)
        if not by:
            continue
        if len(by) == 1 and by[0][0] == rid:   # the row's own check alone: its cell as is
            out[rid] = dict(cells[rid], ids=[rid])
            continue
        res = [str(c.get('result') or '').upper() for _, c in by]
        live = [x for x in res if not x.startswith('OUT OF SCOPE')] or res
        word = next((w for w in ('FAIL', 'NOT TESTED', 'PENDING') if any(x.startswith(w) for x in live)), None) or (
            'OUT OF SCOPE' if all(x.startswith('OUT OF SCOPE') for x in res) else 'PASS' if all(x.startswith('PASS') for x in live) else 'NOT TESTED')   # an empty / unknown result never reads PASS
        out[rid] = {'result': f'{word} ({", ".join(cid for cid, _ in by)})', 'ids': [cid for cid, _ in by],
                    'why': '; '.join(c['why'] for _, c in by if c.get('why') and _word(c.get('result')) == word),
                    'evidence': '<br>'.join(f'**{cid}** {c.get("result") or ""}: {c.get("evidence") or c.get("why") or "none"}' for cid, c in by)}
    return out


def _word(result):
    """A cell's result word ('PASS (V1, V2)' -> PASS); empty or unknown -> NOT TESTED, never PASS."""
    r = str(result or '').upper()
    return next((w for w in ('PASS', 'FAIL', 'NOT TESTED', 'PENDING', 'OUT OF SCOPE') if r.startswith(w)), 'NOT TESTED')


def _runs_cells(md, runs):
    """Each human-doc row over its runs (oldest first): the newest PASS / FAIL decides (a later NOT TESTED, PENDING or OUT OF
    SCOPE never replaces it); 2+ runs: each by env, others after ' · ' with their why; one run: its cell as is."""
    per, out = {}, {}
    for r in runs:
        for rid, c in _row_cells(md, r.get('cells') or {}).items():
            per.setdefault(rid, []).append((r.get('label') or r.get('id') or 'env', c))
    for rid, got in per.items():
        if len(got) == 1:
            out[rid] = got[0][1]
            continue
        words = [_word(c.get('result')) for _, c in got]
        word = words[([i for i, w in enumerate(words) if w in ('PASS', 'FAIL')] or [-1])[-1]]
        same = [f'{env} {", ".join(c.get("ids") or [])}'.strip() for (env, c), w in zip(got, words) if w == word and word in ('PASS', 'FAIL')]
        rest = [f'{env}: {w.lower()} ({", ".join(c.get("ids") or [])})' + (f' — {c["why"]}' if c.get('why') else '') for (env, c), w in zip(got, words) if w != word or not same]
        out[rid] = {'result': word + (f' ({" + ".join(same)})' if same else '') + ''.join(f' · {x}' for x in rest), 'ids': [i for _, c in got for i in c.get('ids') or []],
                    'evidence': '<br>'.join(f'**{env}** ' + (c.get('evidence') or c.get('why') or 'none') for env, c in got)}
    return out


def run_gaps(md, cells, earlier=()):
    """Human-doc rows no check of a run covers and no earlier published run (earlier: their records) covered (pokey finalize refuses them)."""
    filled = _runs_cells(md, list(earlier) + [{'cells': cells or {}}])
    return [rid for rid, *_ in _table_rows(md)[0] if rid not in filled]


def sample_run_doc(tmp):
    """Report adapter selftests: a human doc whose T1 row an env run filled from checks V1 (screen) + V2 (case), and whose T2 row
    keeps that run's PASS (V3) after a later local run left it NOT TESTED -> its path."""
    body = '# Testing: X\n\n| # | Steps | Expected | Result | Evidence |\n|---|---|---|---|---|\n| T1 | open a | a shown | | |\n| T2 | open b | b shown | | |\n'
    cells = {'V1': {'result': 'PASS', 'evidence': '![V1: List](https://img/v1.png "260")', 'screen': 'T1 list'},
             'V2': {'result': 'PASS', 'evidence': '`GET /a -> 200 · po: X1` [Resp](https://f/v2)', 'case': 'T1'},
             'V3': {'result': 'PASS', 'evidence': '`GET /b -> 200`', 'case': 'T2'}}
    p = os.path.join(tmp, 'run-doc.md')
    with open(p, 'w', encoding='utf-8') as fh:
        fh.write(_table_rows(body, _runs_cells(body, [{'label': 'stg', 'cells': cells}, {'label': 'local', 'cells': {'T2': {'result': 'NOT TESTED', 'why': 'read-only'}}}]))[1])
    return p


NO_RUN = re.compile(r'(?is)\s*(|[—–-]|(n/?a|not[ _]tested([ _]local)?|untested|out[ _]of[ _]scope|skip(ped)?|pending|blocked)\b.*)')
EVIDENCE_LINK = re.compile(r'(?i)https?://|!\[|<img\b')
RAN = re.compile(r'(?i)^[\W_]*(pass|not[ _]tested[ _]local)')   # a Result that ran (markup allowed)
THRESHOLD = re.compile(r'(?i)(>=|<=|[<>≥≤=]|\b(at least|at most|max|min)\b)\s*\d')   # a measured Expected
# a quality to measure: a word after a requirement cue or a bound with a unit; qa.qualityWords overrides ('' = off)
QUALITY = (r'(?i)\b(must|should|needs? to|has to|to be|so that|make[sd]?)\W+(\w+\W+){0,3}?(?P<w>fast(er)?|instant(ly)?|prominent|eye-catching|shiny|noticeable|'
           r'readable|legible)\b|(?:<|<=|≤|under|within|below|less than|at most)\s*(?P<n>\d+(?:\.\d+)?)\s*(?:ms|s|sec\w*|min\w*|px|%)(?!\w)')


def split_rows(md, prior=()):
    """AI doc case rows -> (fresh, earlier): earlier = a row unchanged from a published round (any agent's), grandfathered."""
    rows, seen = _table_rows(md, full=True)[0], {r for p in prior for r in _table_rows(p, full=True)[0]}
    return [r for r in rows if r not in seen], [r for r in rows if r in seen]


def _warn_earlier(where, earlier):
    """One WARN line per rule earlier rows break: they never block the caller's round."""
    for rule, ids in earlier.items():
        if ids:
            print(f'WARN {where}: {len(ids)} earlier row(s) {rule} ({", ".join(ids[:8])}{" ..." if len(ids) > 8 else ""}): grandfathered;'
                  ' their owner fixes them in a later round', file=sys.stderr)


def own_part(md, name):
    """QUALITY's text: the heading naming the task ('### X2 — <name>') to the next of its level, + checklist lines; else all."""
    nm, ls = (lambda s: re.sub(r'^\S+ [—–-] ', '', re.sub(r'[\s*_`\\]+', ' ', s or '').strip().lower())), (md or '').split('\n')
    hs, n = [(i, len(m[1]), nm(m[2])) for i, ln in enumerate(ls) if (m := re.match(r'\s*(#+)\s+(.*)', ln))], nm(name)
    hit = max(((h == n, len(h), i, lv) for i, lv, h in hs if len(n) > 8 and len(h) > 8 and (n in h or h in n)), default=None)
    hit = hit and hit[2:]
    if not hit:
        return md or ''
    end = next((i for i, lv, _ in hs if i > hit[0] and lv <= hit[1]), len(ls))
    return '\n'.join(ls[hit[0]:end] + [ln for ln in ls[:hit[0]] + ls[end:] if re.match(r'\s*[-*] \[[ xX]\]', ln)])


def case_gaps(ai_md, human_md=None, task_md='', prior=(), where='testing-ai', human_prior=(), tid='', skip=()):
    """AI doc rule breaks of the rows this round adds or changes (earlier rows and checks: WARN only), each naming its fix;
    with the human doc and task: a human check no AI row ran, a NOT_TESTED_LOCAL row no check carries, an unmeasured quality. -> [str]"""
    qa, out = CFG.get('qa') or {}, []
    rows, earlier = split_rows(ai_md, prior)
    passed = lambda r: (m := RAN.match(r or '')) and m.group(1).lower() == 'pass'
    local = lambda r: (m := RAN.match(r or '')) and m.group(1).lower() != 'pass'
    pre_of = lambda rs: [i for i, r, _, _ in rs if passed(r) and kdocs.PRE_EXISTING.search(r)]
    old = {'waive a failure as pre-existing': pre_of(earlier)}
    if pre := pre_of(rows):
        out.append(f'row(s) {", ".join(pre)} waive a failure as pre-existing: a case here is the task\'s own check: FAIL it, fix it'
                   ' (only a step outside the doc can be pre-existing)')
    for d in qa.get('notLocal') or []:
        try:
            hit_of = lambda rs: [i for i, r, _, text in rs if passed(r) and re.search(d.get('match') or '(?!)', f'{i} | {text}', re.I)]
            hit, old[f'PASS on {d.get("name")} (qa.notLocal)'] = hit_of(rows), hit_of(earlier)
        except re.error as e:
            raise SystemExit(f'kit.local.json qa.notLocal {d.get("name")!r}: match is no regex ({e}): fix it')
        if hit:
            out.append(f'row(s) {", ".join(hit)} PASS on {d.get("name")}, not run locally (qa.notLocal; a stub proves nothing):'
                       ' NOT_TESTED_LOCAL naming the stub; the deployed run tests its human check')
    mx, norm = qa.get('matrix') or {}, lambda v: re.sub(r'[^a-z0-9.]+', '-', str(v).lower()).strip('-')
    want = [(k, str(v)) for k in ('viewports', 'fontScales', 'themes') for v in mx.get(k) or []]
    ui = lambda t: re.search(r'!\[|<img\b|\.(png|jpe?g)\b', t, re.I)
    if want and (ui(ai_md) if not prior else any(ui(' | '.join(r)) for r in rows + earlier)):
        toks = set(re.split(r'[\s,;_|()]+', ' '.join(re.findall(r'(?im)\bMatrix:(.*)$', ai_md)).lower()))   # values or matrix() tags
        miss = [v for k, v in want if norm(v) not in toks and not (k == 'fontScales' and 'f' + norm(v) in toks)]
        fresh_ui = not prior or any(ui(' | '.join(r)) for r in rows)
        if miss and fresh_ui:   # the cases and the exact line: 9 refusals listed values only
            cases = [r[0] for r in (rows if prior else rows + earlier) if r[0] and ui(' | '.join(r))]
            line = ', '.join(('f' if k == 'fontScales' else '') + norm(v) for k, v in want)
            out.append(f'UI cases miss qa.matrix value(s) {", ".join(miss)} (case(s) {", ".join(cases) or "with screenshots"}): run each'
                       f' per variant (lib/browser.py matrix()), then add this line under the cases table: "Matrix: {line}"')
        elif miss:
            old[f'are UI cases missing qa.matrix value(s) {", ".join(miss)}'] = [r[0] for r in earlier if ui(' | '.join(r))]
    _warn_earlier(where, old)
    if human_md is not None:
        hnew, hold = split_rows(human_md, human_prior)
        hid = [r[0] for r in hnew + hold if r[0] and r[0] != '#']
        has = lambda h, i: re.search(rf'(?<![\w-]){re.escape(h)}(?![\w-])', i)   # the AI row's # cell names it: "A3 (T2)"
        ran = [h for h in hid if any(has(h, i) and RAN.match(r or '') for i, r, _, _ in rows + earlier)]
        _warn_earlier(where, {'are human checks no AI row ran': [r[0] for r in hold if r[0] not in ran]})
        if wait := [r[0] for r in hnew if r[0] in skip and r[0] not in ran]:   # another agent's: its finish runs them
            print(f'[{where}] human check(s) {", ".join(wait)} belong to other agents: WAIT', file=sys.stderr)
        if unran := [r[0] for r in hnew if r[0] and r[0] != '#' and r[0] not in ran and r[0] not in skip]:
            add = ', '.join(f'{{"id": "A<n>", "type": "positive", "check": "{h}", ...}}' for h in unran)
            out.append(f'human check(s) {", ".join(unran)} have no AI row that ran them: the loop runs each'
                       ' (its AI row\'s # cell names it: "A3 (T2)")' + (f'; devtools.py cases add {tid} with case(s) {add}, cases result once run,'
                       f' then devtools.py doc "<title>" cases --key {tid}:testing-ai' if tid else ''))
        orphan = [i for i, r, _, _ in rows if local(r) and not any(has(h, i) for h in hid)]
        if orphan:
            out.append(f'row(s) {", ".join(orphan)} are NOT_TESTED_LOCAL but no human check carries them:'
                       ' add one (the deployed run is its only test), named in the # cell')
    words = qa.get('qualityWords', QUALITY)
    if words:
        try:
            found = list(re.finditer(words, task_md or ''))
        except re.error as e:
            raise SystemExit(f'kit.local.json qa.qualityWords is no regex ({e}): fix it, or "" to turn the check off')
        stem = lambda w: re.sub(r'(er|ly)$', '', w.lower())
        terms = {(g.get('n') or stem(g.get('w') or m.group(0))) for m in found for g in [m.groupdict()]}
        miss = sorted(t for t in terms if not any(re.search(rf'(?<![\w.]){re.escape(t)}', text.lower()) and THRESHOLD.search(text) for *_, text in rows + earlier))
        if miss and QUALITY_OK:
            print(f'[{where}] --quality-ok waives {miss}: {QUALITY_OK}', file=sys.stderr)
        elif miss:
            out.append(f'the task states {", ".join(repr(t) for t in miss)}: add a case per term measuring it, a threshold in'
                       ' Expected (contrast() >= 3, layout_issues() count = 0, p95 of 5 runs <= the bound)')
    return out


def bare_evidence(rows):
    """Ids of rows with a Result but no evidence a reader can open (a link, an inline image): a test name or 'same' proves nothing."""
    return [i for i, r, e in rows if not NO_RUN.fullmatch(r or '') and not EVIDENCE_LINK.search(e or '')]


def rows_by_owner(tid, ids, me, spec=None):
    """(mine, {other agent: ids}) by the cases spec's `by`; untagged or no caller: mine."""
    c, theirs = (spec if spec is not None else (state_read(task_file(tid)) or {}).get('cases') or {}) if me else {}, {}
    by = {str(e.get('id')): e['by'] for e in c.get('cases') or [] if isinstance(e, dict) and e.get('by')}
    for i in ids:
        if (o := by.get(re.sub(r'\s*\(.*$', '', str(i)))) and o != me:
            theirs.setdefault(o, []).append(i)
    return [i for i in ids if not any(i in v for v in theirs.values())], theirs


def _round_rows(md):
    """The first cells (round numbers) of the AI doc's Rounds table; None without one."""
    m = ROUNDS_TABLE.search(md or '')
    return None if not m else [_cells(l)[0] for l in m.group(1).splitlines() if l.strip()]


def _after(a, b):
    """Record a (round or run) is newer than b: by seq, else by minute."""
    return a['seq'] > b['seq'] if 'seq' in a and 'seq' in b else a['at'] >= b['at']


def _compose(title, rounds, runs=(), kind=''):
    """Newest version on top (Result / Evidence from env runs newer than it; a fix round after a run starts empty), then env
    runs and earlier rounds newest first under dated headings, each whole; the human doc keeps only rounds an env run tested, the
    rest one 'Replaced drafts (not tested): <dates>' line; one round, no run = unchanged. -> (text, ext)"""
    top = rounds[-1]
    if runs and top['ext'] == '.md' and _after(runs[-1], top):
        top = dict(top, body=_table_rows(top['body'], _runs_cells(top['body'], [r for r in runs if _after(r, top)]))[1])   # every run of this version
    ran = {max(i for i, r in enumerate(rounds) if i == 0 or _after(u, r)) for u in runs}   # each run tested the newest round before it
    shown = [i for i in range(len(rounds) - 1) if kind != 'testing-doc' or i in ran]
    days = sorted({rounds[i]['at'][:10] for i in range(len(rounds) - 1) if i not in shown})
    note = f'Replaced drafts (not tested): {", ".join(days)}' if days else ''
    secs = [(f'{r["label"] or "env"} run {r["at"]}', r) for r in reversed(runs)]
    secs += [(f'Round {i + 1} — {rounds[i]["at"]}{" " + rounds[i]["label"] if rounds[i]["label"] else ""}', rounds[i]) for i in reversed(shown)]
    if not secs and not note:
        return top['body'], top['ext']
    if any(r['ext'] == '.html' for r in [top] + [r for _, r in secs]):
        h = lambda r: _body_of(r['body'] if r['ext'] == '.html' else md_to_html(r['body']))
        body = h(top) + (f'<p>{html.escape(note)}</p>' if note else '') + ''.join(f'<h2>{html.escape(n)}</h2>{h(r)}' for n, r in secs)
        return f'<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title></head><body>{body}</body></html>', '.html'
    return top['body'].rstrip() + ''.join(f'\n\n{x}' for x in ([note] if note else []) + [f'## {n}\n\n{_demote(r["body"]).strip()}' for n, r in secs]) + '\n', '.md'


# ---- testing-doc quality (owner 2026-12-10): a tester starts, finds and judges every check from the doc alone
HEAD_NEED = ('Environment', 'Logins', 'Test data')   # the human doc's header rows (cases spec environment, logins, testData)
BLANK = re.compile(r'(?i)\s*(?:[—–-]|n/?a|tbd|todo|\?)?\s*')
NONE_DATA = re.compile(r'(?i)\s*(?:[—–-]|n/?a\b.*|none\b.*|no\s+(?:test\s+)?(?:data|records?|setup)\b.*)?\s*')
NAV_PATH = re.compile(r'[^\s>›»→]\s*(?:>|›|»|→)\s*[^\s>›»→]')   # step 1: Menu > Screen > Tab
DATA_NEED = re.compile(r'(?i)\b(?:open|pick|select|choose|find|use)\s+(?:an?|the|any)\s+(?:[\w-]+\s+){0,2}?(?:with|that has|that have|which has|whose|having)\b|\ban?\s+(?:existing|charged|paid|cancell?ed|archived|'
                       r'completed|failed|refused|returned|delivered|expired)\b')   # a check that starts from a record of some kind
UI_NOUN = r'(?:tabs?|tables?|buttons?|columns?|modals?|dialogs?|menus?|pages?|screens?|sections?|fields?|lists?|panels?|cards?|links?)'
LABEL_RX = (re.compile(r'(?<![\w\'])(?<!type )(?<!enter )(?<!paste )(?<!fill in )(?<!search for )[\'"“‘]([^\'"“”‘’\n|]{2,80}?)[\'"”’](?!\w)', re.I),   # typed input is no label
            re.compile(r'\b([A-Z][\w&/-]*(?:[ \t]+[A-Z][\w&/-]*){0,3})[ \t]+' + UI_NOUN + r'\b'),
            re.compile(r'(?i:\b(?:click|tap|press|choose|select)\s+(?:on\s+)?(?:the\s+)?)([A-Z][\w&/-]*(?:[ \t]+[A-Z][\w&/-]*){0,3})'))
LEAD_WORD = re.compile(r'(?i)^(?:(?:the|a|an|menu|tab|screen|page|open|go to|click|tap|then|in|on|from|under|check|verify|see|shows?|confirm|find|scroll to|look at)\s+)+')
UI_CASE = re.compile(r'(?i)!\[|<img\b|\.(png|jpe?g|webp|gif)\b|\b(screenshot|browser|on screen|clicks?|taps?)\b')   # an AI case run in the UI
LABEL_FILES = re.compile(r'(?i)(^|/)(i18n|l10n|locales?|langs?|translations?|messages)(/|[._-])|\.(po|resx|strings|arb)$|(^|/)res/values[^/]*/strings\.xml$')
UI_GLOBS = [':(icase)' + p for p in ('*.vue', '*.tsx', '*.jsx', '*.ts', '*.js', '*.html', '*.htm', '*.cshtml', '*.razor', '*.svelte', '*.xml', '*.dart',
            '*.po', '*.resx', '*.strings', '*.arb', '*i18n*', '*l10n*', '*locale*', '*lang/*', '*langs/*', '*messages*', '*translations*')]   # an unchanged repo's screen text
_UIF = {}


def _check_rows(md):
    """The human doc's check rows [(id, steps, expected)] by the '#', '*step*' and '*expect*' columns."""
    out, cols = [], None
    for line in md.split('\n'):
        c = _cells(line) if line.lstrip().startswith('|') else None
        low = [x.lower() for x in c] if c else []
        if c and '#' in low and any('step' in x for x in low):
            cols = (low.index('#'), next(i for i, x in enumerate(low) if 'step' in x), next((i for i, x in enumerate(low) if 'expect' in x), -1))
        elif c and cols and not re.fullmatch(r'[\s|:-]+', line) and len(c) > max(cols):
            out.append((c[cols[0]], c[cols[1]], c[cols[2]] if cols[2] >= 0 else ''))
        elif not c:
            cols = None
    return out


def _step1(steps):
    """A steps cell's first step ('1. A > B 2. C' -> 'A > B')."""
    return re.split(r'(?:<br>|\s)\s*2[.)]\s', re.sub(r'^\s*1[.)]\s*', '', steps or ''), maxsplit=1)[0].strip()


def _labels(steps, expected):
    """Screen labels a check names: quoted text, a Capitalised name before a UI noun or after click, step 1's path parts."""
    found = [m.group(1) for rx in LABEL_RX for t in (steps, expected) for m in rx.finditer(t or '')]
    if NAV_PATH.search(s1 := _step1(steps)):
        found += [re.sub(r'\s+' + UI_NOUN + r'$', '', p.strip(' .:*`'), flags=re.I) for p in re.split(r'[>›»→]', s1.split(':', 1)[0])]   # the path only
    out = [LEAD_WORD.sub('', x.strip(' .:*`')).strip() for x in found]
    return list(dict.fromkeys(x for x in out if len(x) > 1 and not re.search(r'\d|[{}<>]', x)))


def ui_facts(tid):
    """The task's changes over its loop worktree and tracked MRs (repos[].checkout at the MR head, else the host's change
    list), the other repos[] at origin/<target> -> {'ui': changed UI files, 'has': label -> True / False / None (no app
    text readable: unchecked)}."""
    if tid in _UIF:
        return _UIF[tid]
    def git(g, *a):
        r = kproc.git(g, '-c', 'core.quotepath=false', *a, timeout=90)   # param-ok: hang bound; it ends git's children too
        return subprocess.CompletedProcess(a, r.code, r.out, r.err)   # an absent head then goes through mr.changes
    srcs, ui, text, partial, gap = [], [], [], False, ''
    local_pass(tid)
    last = getattr(local_pass, 'last', None) or {}
    if (d := str(last.get('dir') or '')) and os.path.isdir(d):
        srcs.append((d, f'origin/{target_of(d) or "main"}', str(last.get('head') or '') or 'HEAD'))
    host, loop = host_kind(GITLAB_HOST), bool(srcs)
    for ref in ((read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs') or []:
        if not (r := _norm_ref(ref)) or not isinstance(m := _host('mr.get', type=host, repo=_ref_path(host, r[0]), n=r[1]), dict) or not m.get('sha'):
            continue
        if loop and m.get('merged_at') and _at_time({'at': m['merged_at']}) < _at_time(last):   # merged before this round's loop: an earlier round's MR (!7214)
            continue
        co = checkout_of(r[0])
        if co and os.path.isdir(co):
            git(co, 'fetch', '-q', 'origin', m.get('target_branch') or 'main', m.get('source_branch') or '')
            if not git(co, 'cat-file', '-e', f'{m["sha"]}^{{commit}}').returncode:
                srcs.append((co, f'origin/{m.get("target_branch") or "main"}', m['sha']))
                continue
        ch, partial = _host('mr.changes', type=host, repo=_ref_path(host, r[0]), n=r[1]), True   # this repo's app text unreadable
        for c in (ch.get('changes') if isinstance(ch, dict) else None) or []:
            f = str(c.get('new_path') or '')
            ui += [f] if UI_FILES.search(f) else []
            text += [ln[1:] for ln in str(c.get('diff') or '').split('\n') if ln.startswith('+')] if UI_FILES.search(f) or LABEL_FILES.search(f) else []
    trees = []
    for g, base, head in dict.fromkeys(srcs):
        named = git(g, 'diff', '--name-only', f'{base}...{head}')
        if named.returncode:
            gap = f'git diff {base}...{head} failed in {g} ({named.stderr.strip()[:120]}): which screens changed is not known; fetch there and run again'
        files = [f for f in named.stdout.splitlines() if f.strip()]
        ui += [f for f in files if UI_FILES.search(f)]
        if lf := [f for f in files if UI_FILES.search(f) or LABEL_FILES.search(f)][:200]:
            text += [ln[1:] for ln in git(g, 'diff', '-U0', f'{base}...{head}', '--', *lf).stdout.split('\n') if ln.startswith('+')]
        trees.append((g, head, []))
    common = lambda g: os.path.normcase(git(g, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    seen = {common(g) for g, _, _ in trees}
    for r in (CFG.get('repos') or []) if trees or partial else []:   # a backend-only change: its labels live in an unchanged repo
        co, tb = (r.get('checkout') or '', f'origin/{r.get("target") or "main"}') if isinstance(r, dict) else ('', '')
        if co and os.path.isdir(co) and (c := common(co)) not in seen and not git(co, 'rev-parse', '-q', '--verify', tb + '^{commit}').returncode:
            seen.add(c); trees.append((co, tb, UI_GLOBS))   # its UI and text files only: a backend string is no screen label
    ere = lambda s: '[[:space:]]+'.join(''.join('\\' + ch if ch in '.[]()*+?{}|^$\\' else ch for ch in w) for w in s.split())
    memo = {}

    def seen_in(label, t):   # None: the search itself failed (1 = not found)
        rc = git(t[0], 'grep', '-q', '-i', '-E', '-e', '[\'"`>][[:space:]]*' + ere(label) + '[[:space:]]*[\'"`<]', t[1], '--', *t[2]).returncode
        return {0: True, 1: False}.get(rc)

    def in_trees(label):   # the change's own tree first, the others at once
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            first = seen_in(label, trees[0]) if trees else False
            got = [first, *(ex.map(lambda t: seen_in(label, t), trees[1:]) if trees and not first else ())]
        return True if True in got else None if None in got else False

    def has(label):   # the label as a whole string or element text: 'Label', "Label", >Label<
        if label in memo:
            return memo[label]
        found = True if any(re.search(r'[\'"`>]\s*' + r'\s+'.join(map(re.escape, label.split())) + r'\s*[\'"`<]', t, re.I) for t in text) else in_trees(label)
        memo[label] = True if found else False if found is False and trees and not partial else None
        return memo[label]
    _UIF[tid] = {'ui': list(dict.fromkeys(ui)), 'has': has, 'gap': gap}
    return _UIF[tid]


def _needs_data(md):
    """True when the human doc's Test data row names data or a check starts from a record of some kind."""
    td = re.search(r'(?im)^\|\s*Test data\s*\|([^|\n]*)\|', md)
    return bool(td and not NONE_DATA.fullmatch(td.group(1))) or any(DATA_NEED.search(s) for _, s, _ in _check_rows(md))


def human_doc_gaps(body, prior=(), scope=''):
    """The human doc's quality gaps, each naming its fix (testing.md "Test cases"): empty header cells; a check whose step 1 is no
    Menu > Screen > Tab path; data the checks need with no numbered creation steps under "Before you start"; a screen label
    no changed UI file or app text holds (where readable; a value Test data or "Before you start" creates is data). Rows a
    published round holds (prior) are judged once."""
    out, fresh = [], {r[0] for r in split_rows(body, prior)[0]}
    head = {k: m.group(1) if (m := re.search(r'(?im)^\|\s*' + re.escape(k) + r'[^|\n]*\|([^|\n]*)\|', body)) else '' for k in HEAD_NEED}
    if empty := [k for k, v in head.items() if BLANK.fullmatch(v)]:
        out.append(f'header cell(s) {", ".join(empty)} empty: the test env, the login role (never a password), the records to use or "none"')
    rows = [r for r in _check_rows(body) if r[0] in fresh and 'no ui trigger' not in r[1].lower()]
    if nav := [i for i, s, _ in rows if not NAV_PATH.search(_step1(s))]:
        out.append(f'check(s) {", ".join(nav)}: step 1 is no path to the screen: "1. <Menu> > <Screen> > <Tab>: ..." with the labels the app shows')
    sec = re.search(r'(?ims)^#+\s*(?:Before you start|Test data|Setup)[^\n]*\n(.*?)(?=^#+\s|\Z)', body)
    if _needs_data(body) and not (sec and re.search(r'(?m)^\s*\d+[.)]\s+\S', sec.group(1))):
        out.append('the checks need data but "Before you start" has no numbered steps creating it: "1. <Menu> > <Screen>: create <record> named \'<value>\' with status <Value>", one per record')
    src = head['Test data'] + '\n' + (sec.group(1) if sec else '')   # the values it creates: quoted names, status / named values
    made = {v.strip().lower() for v in re.findall(r'(?<![\w\'])[\'"“‘`]([^\'"“”‘’`\n|]{2,80}?)[\'"”’`](?!\w)', src)} | \
           {v.lower() for v in re.findall(r'(?i)\b(?:status|state|named|called)(?:\s*[:=]\s*|\s+(?:to|as|is|of)\s+|\s+)((?-i:[A-Z])[\w-]*(?:[ \t]+(?-i:[A-Z])[\w-]*){0,3})', src)}
    data = lambda x: x.lower() in made   # a whole created value ('Acme Ltd', 'Delivered'), never a word in a sentence
    has = ui_facts(scope)['has'] if scope and rows else None
    if has and (g := ui_facts(scope).get('gap')):
        out.append(g)
    miss = [(i, x) for i, s, e in rows for x in _labels(s, e) if has and not data(x) and has(x) is False]
    if miss:
        out.append('label(s) ' + ', '.join(f'{i} {x!r}' for i, x in miss) + ' not found in the changed UI / text files or the app at the MR head:'
                   ' name each screen, tab, column and button exactly as the app shows it (a value the setup creates: quote it in Before you start)')
    return out


def ai_doc_gaps(ai_md, human_md, tid):
    """The AI doc against the change: a UI change needs a UI case (run in the browser, a screenshot); checks that need data need
    a Setup naming it (ids), never "n/a". No AI doc: no gaps (process.docs decides whether one is due)."""
    if not (ai_md or '').strip():
        return []
    out, ui = [], ui_facts(tid)['ui'] if tid and human_md and _check_rows(human_md) else []
    if ui and not any(UI_CASE.search(' | '.join(r)) or (tid and re.search(r'(?i)(?:^|\|)\s*UI\s*\|\s*waiv', ' | '.join(r)) and _loop_waived(tid)) for r in _table_rows(ai_md, full=True)[0]):
        out.append(f'UI files changed ({", ".join(ui[:3])}{" ..." if len(ui) > 3 else ""}) but the AI doc has no UI case: run each human check'
                   ' it names in the browser (pokey), a screenshot as its evidence (loop waived: a row "UI | waived, <person> checks on staging")')
    if human_md and _needs_data(human_md) and any(not re.search(r'\b(?:[A-Za-z]{1,8}[-#]?\d+|\d{3,})\b', m) for m in re.findall(r'(?im)^\s*Setup[^:\n]*:\s*(?:n/?a|none)\b(.*)$', ai_md)):   # ids named after it: not empty (!9665)
        out.append('the AI doc says "Setup: n/a" but the human checks need data: name the records the loop created (ids) and their cleanup')
    return out


def quality_waived(where, gaps, key='', quiet=False):
    """--quality-ok on finish or doc: the gaps printed and logged, never silent (quiet: a pre-check whose publish logs them); True when waived."""
    if gaps and QUALITY_OK and not quiet:
        print(f'[{where}] --quality-ok waives: {"; ".join(gaps)} ({QUALITY_OK})', file=sys.stderr)
        kitlog('calls', 'quality-override', {'key': key or where, 'gaps': gaps, 'reason': QUALITY_OK})
    return bool(gaps and QUALITY_OK)


QUALITY_LINE = '**Quality check waived (--quality-ok):**'


def quality_line(body, kind):
    """--quality-ok on a testing doc (finish or doc, any route): its reason as the last line, once (the reader sees who checks)."""
    return body.rstrip('\n') + f'\n\n{QUALITY_LINE} {QUALITY_OK}\n' if QUALITY_OK and kind in ('testing-doc', 'testing-ai') and QUALITY_LINE not in body else body


def merge_quality_gap(tid, iid):
    """ai_doc_gaps at merge over the task's published docs (a doc --key route never ran finish); the AI doc's waiver line passes."""
    ai, hd = (((_pub_read(f'{tid}:{k}').get('rounds') or [{}])[-1].get('body') or '') for k in ('testing-ai', 'testing-doc'))
    if not (q := ai_doc_gaps(ai, hd, tid)):
        return ''
    pr = _pub_read(f'{tid}:testing-ai')
    if QUALITY_LINE in ai or (pr.get('qualityWaived') and pr.get('waivedRounds') == len(pr.get('rounds') or [])):   # the AI doc's own waiver only (a human doc's waiver is for its own gaps); recorded when the doc is not published (steps.docs.testing-ai off)
        print(f'[merge] !{iid}: AI doc gaps waived by its published line: {"; ".join(q)}', file=sys.stderr)
        return ''
    return (f'!{iid}: task {tid}\'s AI doc: {"; ".join(q)}. Fix it (devtools.py doc "<title>" <ai.md> --key {tid}:testing-ai), or waive:'
            f' the same doc command with --quality-ok "<why; who checks it>" (logged); merge again\nNOT_MERGED')


def _check_doc(kind, scope, path, body, prior=(), quiet=False):
    """testing-doc (human, positive cases, after the loop PASS) / testing-ai (the loop record, every case): their tables;
    row rules judge only rows no published round holds (prior), so one agent's round passes on a shared doc."""
    if GOALS_MARK.search(body):
        raise SystemExit(f'{path} is the local goals file (templates.md "Test cases"): never published; publish the AI doc'
                         ' (`doc "<title>" cases --key <task>:testing-ai`) and, after the loop PASS, the human doc. Nothing was published.')
    hh = human_head()
    tb, name, tpl = (CHECKS_TABLE if hh == HUMAN_HEAD else re.compile(r'(?im)^\|\s*' + r'\s*\|\s*'.join(map(re.escape, hh)) + r'\s*\|'), '| ' + ' | '.join(hh) + ' |', 'Human testing doc') if kind == 'testing-doc' else \
        (AI_TABLE, '| # | Type | Steps / API call + payload | Expected | Result | Evidence |', 'Testing doc (AI)')
    tb = next((re.compile(d['headerRx']) for d in docs() if d['key'] == kind and d['headerRx']), tb)   # process.docs[].headerRx
    if not tb.search(body):
        want = name.strip('| ').split(' | ')
        hit = lambda r: {c.strip().lower() for c in r.strip('|').split('|')} & {c.lower() for c in want}
        rows = [ln.strip() for ln in body.splitlines() if re.match(r'\s*\|.*\|\s*$', ln) and not re.match(r'\s*\|[\s:|-]+\|\s*$', ln)]
        have = max(rows, key=lambda r: len(hit(r)), default='')
        miss = [c for c in want if c.lower() not in hit(have)] if len(hit(have)) >= 2 else []
        raise SystemExit(f'{path} has no case table "{name}" (templates.md "Test cases")'
                         + (f'; its closest table header "{have}" lacks {", ".join(miss)}: rename the cell(s) to the expected text' if miss else '')
                         + '. Nothing was published.')
    neg = re.search(r'(?im)^\|[^\n]*\|\s*negative\s*\|', body)
    if kind == 'testing-doc' and neg:
        raise SystemExit(f'{path} has a negative row: the human doc holds positive cases only; negative ones go in the AI doc. Nothing was published.')
    _table_rows(body, bad=(bad := []))
    if bad := [r for r in bad if not any(r in p for p in prior)]:   # every later check would miss such a row
        raise SystemExit(f'{path}: row(s) {", ".join(_cells(r)[0] for r in bad)} have more or fewer cells than the header: write a | inside a cell as \\|. Nothing was published.')
    if kind == 'testing-doc' and (re.search(r'!\[', body) or any(r or e for _, r, e in _table_rows(body)[0])):
        raise SystemExit(f'{path} has evidence or results: the human doc ships with Result / Evidence empty; a deployed-env run fills them'
                         ' (local evidence lives in the AI doc). Nothing was published.')
    if kind == 'testing-doc' and (api := [r[0] for r in split_rows(body, prior)[0] if API_WORDS.search(r[3])]):
        raise SystemExit(f'{path}: row(s) {", ".join(api)} name an API call or endpoint: a human check says what a person clicks or types and'
                         ' what they see on screen (templates.md "Test cases"). Nothing was published.')
    if kind == 'testing-ai':
        if not neg:
            raise SystemExit(f'{path} has no negative row: the AI doc covers every positive and negative case (templates.md "Test cases"). Nothing was published.')
        fresh, earlier = split_rows(body, prior)
        _warn_earlier(f'{scope}:{kind}', {'lack an Evidence link': bare_evidence([r[:3] for r in earlier])})
        bare, theirs = rows_by_owner(scope, bare_evidence([r[:3] for r in fresh]), me_agent())
        if theirs:
            print(f'[{scope}:{kind}] WARN rows without Evidence of other agents: {theirs}', file=sys.stderr)
        if bare:
            raise SystemExit(f'{path}: row(s) {", ".join(bare)} have a Result but no Evidence link: upload the proof (devtools.py evidence),'
                             ' put its link or inline image in the cell, never a bare file or test name. Nothing was published.')
        gaps = case_gaps(body, prior=prior, where=f'{scope}:{kind}')
        if gaps:
            raise SystemExit(f'{path}: ' + '; '.join(gaps) + '. Nothing was published.')
        return   # published every loop round: it is the loop's record
    ok, ev = local_pass(scope)
    if not ok and loop_gate(f'{scope}:{kind}', ev, scope):
        raise SystemExit(f'{kind} of {scope} refused: its local test loop is {"at " + repr(ev) if ev else "not recorded"}, not PASS.'
                         f' Run the loop until every case passes, then `crafty.py checkpoint -Step loop -Item {scope} -Evidence "round <n> PASS"`.'
                         ' Nothing was published.')
    if (gaps := human_doc_gaps(body, prior, scope)) and not quality_waived(f'{scope}:{kind}', gaps, quiet=quiet):
        raise SystemExit(f'{path}: ' + '; '.join(gaps) + ' (testing.md "Test cases"; --quality-ok "<why; who checks it instead>" waives, logged). Nothing was published.')


def publish_gates(key, path, body, run=None, quiet=False):
    """A publish's refusals before any write (finish runs both docs' first, quiet): testing docs' _check_doc, sections, code."""
    scope, _, kind = key.rpartition(':')
    if kind in ('testing-doc', 'testing-ai') and run is None:
        _check_doc(kind, scope, path, body, [r['body'] for r in _pub_read(key).get('rounds') or []], quiet)
    if path.lower().endswith('.md') and not PROSE_OK and (gaps := doc_section_gaps('qa-report' if run is not None else kind, body)):
        raise SystemExit(f'{path}: {kind} sections (templates.md "Writing standards"): {"; ".join(gaps)}. Nothing was published.')
    with contextlib.suppress(ImportError):   # docs.<kind>.code: a human doc carries no code (owner 2026-12-01)
        from kitbag import code_findings
        if path.lower().endswith('.md') and (cf := code_findings('qa-report' if run is not None else kind, body, 'gdoc')):
            if not CODE_OK:
                raise SystemExit(f'{path}: {"; ".join(cf)}. Nothing was published.')
            kitlog('calls', 'code-override', {'kind': kind, 'key': key, 'why': CODE_OK})


def publish(key, title, path, parent=None, mode=None, label='', run=None, run_id=''):
    """Publish or update by key: the first call creates the doc, later calls update it (append: a dated round on top; replace:
    the new text). run = {check id: {result, evidence, case, screen}} of a deployed-env run (pokey finalize on <task>:testing-doc):
    fills the human doc's Result / Evidence per row (_row_cells), adds the report as a dated '<env> run' section (run_id: replaces
    its own); no human doc yet -> published as <scope>:qa-report."""
    scope, _, kind = key.rpartition(':')
    if not scope or not kind:
        raise SystemExit(f'--key {key!r}: use <task or run>:<kind>, e.g. 86abc:testing-doc')
    with open(path, encoding='utf-8') as fh:
        body = fh.read()
    if run is not None and not _pub_read(key).get('rounds'):
        key, kind, run = f'{scope}:qa-report', 'qa-report', None
    body = body if run is not None else quality_line(body, kind)
    publish_gates(key, path, body, run)
    bare = bare_evidence([(i, (c or {}).get('result'), (c or {}).get('evidence')) for i, c in (run or {}).items()])
    if bare:
        print(f'[publish] {key}: run row(s) {", ".join(bare)} have a Result but no Evidence link or inline image', file=sys.stderr)
    if kind in ('testing-doc', 'testing-ai') and mode == 'replace':
        print(f'[publish] {key}: a testing doc keeps every round and run: --mode replace ignored', file=sys.stderr)
        mode = 'append'
    f = _pub_file(key)
    with locked(f):
        rec = _pub_read(key)
        rounds, runs = list(rec.get('rounds') or []), list(rec.get('runs') or [])
        if kind == 'testing-ai' and run is None:   # the loop history: appended, never rewritten
            had, have = _round_rows(rounds[-1]['body']) if rounds else None, _round_rows(body)
            if have is None and (not rounds or had is not None):
                raise SystemExit(f'{path} has no Rounds table "| Round | Date | Cases run | Result | Bugs found | Fix commit | Retest |" (templates.md'
                                 ' "Test cases"): one row per loop round. Nothing was published.')
            lost = [r for r in had or [] if r not in have]
            if lost:
                raise SystemExit(f'{path} dropped Rounds row(s) {", ".join(lost)} of the published doc: rounds are appended, earlier rows stay. Nothing was published.')
            if have is None:
                print(f'[publish] {key}: no Rounds table (a doc from before it): add one from templates.md "Test cases"', file=sys.stderr)
        new = {'at': time.strftime('%Y-%m-%d %H:%M'), 'seq': time.time(), 'label': label, 'ext': os.path.splitext(path)[1].lower(), 'body': body,
               'src': os.path.normcase(os.path.abspath(path))}   # finish re-renders only a round that came from the cases spec
        stale = bool(rounds and runs) and _after(runs[-1], rounds[-1])
        if run is not None:
            runs = [r for r in runs if not (run_id and r.get('id') == run_id)] + [dict(new, cells=run, **({'id': run_id} if run_id else {}))]
            if rounds and (gap := run_gaps(rounds[-1]['body'], run, [r for r in runs[:-1] if _after(r, rounds[-1])])):
                print(f'[publish] {key}: row(s) {", ".join(gap)} no run covers stay empty', file=sys.stderr)
        elif kind in ('testing-doc', 'testing-ai') and rounds and rounds[-1]['body'] == body and not stale:
            pass   # same text again (finish after the last loop round): no new round
        else:
            rounds = (rounds if (mode or PUB_KINDS.get(kind, 'replace')) == 'append' else []) + [new]
        old = rec.get('rounds') or []   # v<n>: +1 per new text, never for the same text again
        ver = int(rec.get('ver') or len(old)) + (1 if rounds and rounds[-1] is new and (not old or old[-1].get('body') != body) else 0)
        title = doc_title(scope, kind, rec.get('title') or title, max(ver, 1))
        try:
            with _going(f'publish {key}', scope):
                url = _render(key, rec, title, rounds, runs, parent)
        except SystemExit as e:
            if getattr(e, 'doc', None):   # made, not shared: no link is published, the next publish reuses and shares it
                state_write(f, {**rec, 'key': key, 'unshared': e.doc})
            raise
        rec.pop('unshared', None)
        _pub_write(key, {**rec, 'key': key, 'title': title, 'ver': max(ver, 1), 'url': url, 'type': REPORT_TYPE,
                         'updated': new['at'], 'rounds': rounds, 'runs': runs})
    return url


DOC_KIND_NAMES = {'testing-goals': 'Testing goals', 'testing-doc': 'Testing doc', 'testing-ai': 'Testing doc (AI)', 'qa-report': 'QA report',
                  'spec': 'Spec', 'brief': 'Brief', 'retro': 'Retro', 'runbook': 'Runbook', 'video-analysis': 'Video analysis'}


def doc_title(scope, kind, title, ver):
    """A keyed task's doc (naming on): `<KEY> <Kind> v<n> — <outcome>` (kitbag.py naming make doc), the outcome from the task name;
    else the given title (old style: accepted one version, warned)."""
    k = task_key(scope)
    if not k:
        if naming_on() and not re.match(KEY_RX, str(title)):
            print(f'[publish] {scope}:{kind}: no kit key on {scope}: old-style title {title!r} kept (one version; tracker create keys new tasks)', file=sys.stderr)
        return title
    nm = re.sub(r'\s*\(was [^)]*\)\s*$', '', _KEYS.get(f'name:{scope}', ''))
    out = (nm[km.end():] if (km := re.match(KEY_RX, nm)) else nm).strip() or re.sub(rf'^\S+ v\d+ — ', '', str(title))   # make's clean drops an old [Type] Area: head
    return naming().make('doc', {'key': k, 'kind': DOC_KIND_NAMES.get(re.sub(r'-[0-9a-f]{8}$', '', kind), kind.replace('-', ' ').capitalize()), 'ver': ver, 'title': out})


def _render(key, rec, title, rounds, runs, parent=None):
    """Compose a key's rounds and runs and publish them over its earlier doc -> URL."""
    text, ext = _compose(title, rounds, runs, key.rpartition(':')[2])
    tg = doc_tags(key.rpartition(':')[0])
    text = with_tags(text, ext, tg) if naming_on() else text   # naming off: the doc as before
    out = doc_path(key, ext)
    with open(out, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)
    own = {'markdown': out, 'html': os.path.splitext(out)[0] + '.doc.html'}.get(REPORT_TYPE)   # kept types: one file per key, never per title
    url = make_doc(title, out, parent, rec.get('url') or rec.get('unshared') or own, tg, rec.get('tags') or (), **({'reshare': True} if rec.get('unshared') else {}))
    rec['tags'] = tg   # the caller writes rec: the next publish nulls tags gone since
    if rec.get('url') and url != rec['url']:
        print(f'[publish] {key}: reports.type {REPORT_TYPE} could not update {rec["url"]} in place: new link {url}', file=sys.stderr)
    return url
