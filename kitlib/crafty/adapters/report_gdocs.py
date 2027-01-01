# Usage: loaded by devtools.py from adapters/. Exit codes: none here (its verbs exit through devtools.py).
"""Report adapter gdocs: reports.type gdocs = a Google Doc through the gws CLI (Markdown converted to HTML first), shared per
reports.share (anyone (default) | domain:<domain> | none); evidence = a Drive folder (reports.driveParent / driveParent), one
image src per file. Loaded by devtools.py from kitlib/crafty/adapters/."""
import hashlib, json, os, re, sys, time
# Sections: L11-58 drive · L61-128 publish · L131-210 selftest

dt = None   # devtools.py, set by register


# ---- drive: gws calls, share, create, update, tag properties
def gws(*args, params=None, body=None, upload=None, sec=None):
    """Invoke `gws` Google Workspace CLI with optional JSON params/body or upload file."""
    if not dt.GWS:
        raise SystemExit('reports.type is gdocs but the gws CLI is not on PATH (or set "reports": {"type": "markdown"})')
    cmd = [dt.GWS, *args] + (['--params', json.dumps(params)] if params is not None else []) + (['--json', json.dumps(body)] if body is not None else [])
    # gws uploads only cwd files
    return dt._json(dt._run(cmd + ['--upload', os.path.basename(upload)] if upload else cmd, cwd=upload and os.path.dirname(os.path.abspath(upload)), **({'sec': sec} if sec else {})))


SHARE_WAITS = (0, 2, 6)   # seconds before each share try: a Google 5xx / rate limit passes on a retry (2026-12-02: a 500 left a folder unshared)


def _share(fid, what, warn=False):
    s = str(dt.RCFG.get('share') or 'anyone')   # anyone | domain:<domain> | none
    if s == 'none':
        return
    par, body = {'fileId': fid, 'supportsAllDrives': True}, {'type': 'domain', 'role': 'reader', 'domain': s[7:]} if s[:7] == 'domain:' else {'type': 'anyone', 'role': 'reader'}
    for wait in SHARE_WAITS:
        time.sleep(wait)
        p = gws('drive', 'permissions', 'create', params=par, body=body)
        if (isinstance(p, dict) and p.get('id')) or not re.search(r'(?i)\b(5\d\d|429)\b|backendError|internal|rateLimit|timed? ?out', str(p)):
            break
    if not (isinstance(p, dict) and p.get('id')):
        m = (f"{what} was uploaded but not shared ({s}): {str(p)[:300]} - share again: gws drive permissions create --params '{json.dumps(par)}' "
             f"--json '{json.dumps(body)}' (or by hand; a 401 / 403: fix gws auth)")
        if not warn:
            raise SystemExit(m)
        print('warning: ' + m, file=sys.stderr)


def _create(name, mime, parent, upload=None, sec=None):
    b = {'name': name, **({'mimeType': mime} if mime else {}), **({'parents': [parent]} if parent else {})}
    return gws('drive', 'files', 'create', params={'supportsAllDrives': True, 'fields': 'id,webViewLink'}, body=b, upload=upload, sec=sec)


def _update(fid, path, title, sec=None):
    """Replace a Google Doc's content and title (its v<n>, a renamed task) in place (Drive files.update + media; HTML tables and images convert as on create)."""
    return gws('drive', 'files', 'update', params={'fileId': fid, 'supportsAllDrives': True, 'fields': 'id'}, body={'name': title}, upload=path, sec=sec)


def _tag_props(fid, a):
    """Drive file properties kit-tag-<tag> = 1 per task tag (search: properties has { key='kit-tag-wave-2' and value='1' }), old
    ones nulled; Drive labels need an admin-published label, so the kit uses properties + the doc's 'Tags:' line."""
    new, old = list(a.get('tags') or []), [t for t in a.get('oldTags') or [] if t not in (a.get('tags') or [])]
    if new or old:
        gws('drive', 'files', 'update', params={'fileId': fid, 'supportsAllDrives': True, 'fields': 'id'},
            body={'properties': {**{f'kit-tag-{t}': None for t in old}, **{f'kit-tag-{t}': '1' for t in new}}})


# ---- publish: a doc, its evidence folder
def publish(a):
    """Create or update a Google Docs report using gws CLI."""
    m = re.search(r'docs\.google\.com/document/d/([\w-]+)', a.get('url') or '')
    if m:   # an earlier publish of this key: the same doc and link
        html = dt._html_of(a)
        was = gws('drive', 'files', 'get', params={'fileId': m.group(1), 'fields': 'lastModifyingUser(me)', 'supportsAllDrives': True})
        if isinstance(was, dict) and (was.get('lastModifyingUser') or {}).get('me') is False:
            print(f'warning: {a["url"]} was edited by somebody else since the last publish; this publish replaces their text (File > Version history keeps it)', file=sys.stderr)
        r = _update(m.group(1), html, a['title'])
        if 'timed out' in str(r) and hasattr(dt, 'net_sec'):   # a slow upload, not a lost doc: once more with double the time (same content)
            print(f'warning: gws timed out updating {a["url"]}: retrying once with {2 * dt.net_sec()} s', file=sys.stderr)
            r = _update(m.group(1), html, a['title'], sec=2 * dt.net_sec())
        if isinstance(r, dict) and r.get('id') == m.group(1):
            if a.get('reshare'):   # made by an earlier publish whose share failed
                _share_doc(m.group(1), f'https://docs.google.com/document/d/{m.group(1)}/edit')
            _tag_props(m.group(1), a)
            return f'https://docs.google.com/document/d/{m.group(1)}/edit'
        if not re.search(r'(?i)\b404\b|notFound|insufficientFilePermissions|appNotAuthorizedToFile', str(r)):   # a 503 or 429 passes; a new doc would break every link to this one
            raise SystemExit(f'gws could not update {a["url"]} ({str(r)[:200]}): run the same command again. Nothing was published.')
        print(f'warning: gws could not update {a["url"]} ({str(r)[:200]}): publishing a new doc', file=sys.stderr)
    r = _create(a['title'], 'application/vnd.google-apps.document', a.get('parent') or dt.CFG.get('driveParent'), dt._html_of(a))
    if 'id' not in r:
        raise SystemExit(f'gws upload failed: {r}')
    url = f"https://docs.google.com/document/d/{r['id']}/edit"
    _share_doc(r['id'], url)
    _tag_props(r['id'], a)
    return url


def _share_doc(fid, url):
    """_share for a report doc: the refusal carries the doc (.doc), so publish records it and the next run shares that one."""
    try:
        _share(fid, url)
    except SystemExit as e:
        e.doc = url
        raise


def _again(path, folder):
    """A second try for a file whose upload gave no id: the copy a timed-out call left in the folder (same name and content), else one more upload."""
    name = os.path.basename(path)
    q = lambda s: s.replace('\\', '\\\\').replace("'", "\\'")
    with open(path, 'rb') as fh:
        md5 = hashlib.md5(fh.read()).hexdigest()   # Drive's own checksum field, no secret
    r = gws('drive', 'files', 'list', params={'q': f"'{q(folder)}' in parents and name = '{q(name)}' and trashed = false", 'fields': 'files(id,webViewLink,md5Checksum)',
                                              'supportsAllDrives': True, 'includeItemsFromAllDrives': True})
    there = next((f for f in (r.get('files') if isinstance(r, dict) else None) or [] if f.get('md5Checksum') == md5 and f.get('id')), None)
    return there or _create(name, None, folder, path, sec=2 * dt.net_sec())


def evidence(a):
    """Upload QA evidence files to a Google Drive folder via gws CLI."""
    fid, link, out = a.get('folder'), None, {}
    if not fid:
        f = _create(a['name'], 'application/vnd.google-apps.folder', a.get('parent') or dt.CFG.get('driveParent'))
        fid, link = f.get('id') or sys.exit(f'gws: evidence folder not created: {str(f)[:300]}'), f.get('webViewLink')
    _share(fid, link or f'folder {fid}', warn=True)   # a reused one too: its first share may have failed
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(5) as pool:   # one by one: 103 s median a call
        done = list(pool.map(lambda p: _create(os.path.basename(p), None, fid, p), a['files']))
    for p, r in zip(a['files'], done):   # one that fails twice is left out (the caller warns)
        if not r.get('id'):
            print(f'warning: {os.path.basename(p)} did not upload ({str(r)[:200]}): once more with {2 * dt.net_sec()} s', file=sys.stderr)
            r = _again(p, fid)
        if r.get('id'):
            out[os.path.basename(p)] = {'id': r['id'], 'link': r.get('webViewLink'), 'src': 'https://drive.google.com/uc?export=view&id=' + r['id']}
    return {'folderId': fid, 'folderLink': link, 'label': 'Drive folder', 'files': out}


# ---- selftest: recorded gws replies
def selftest(expect, tmp, md):
    """On recorded gws replies (no network); devtools.py selftest calls it with reports.type gdocs set."""
    global gws
    calls, real, gws0 = [], dt.GWS, gws
    png = os.path.join(tmp, 'g.png')
    open(png, 'wb').close()
    FILE = {'kind': 'drive#file', 'id': '1AbC', 'webViewLink': 'https://docs.google.com/document/d/1AbC/edit?usp=drivesdk'}

    def use(rcfg, reply=lambda a: {'kind': 'drive#permission', 'id': 'anyoneWithLink'} if 'permissions' in a else FILE):
        global gws
        calls.clear()
        dt.RCFG = rcfg
        gws = lambda *a, **k: calls.append((a, k)) or reply(a)
        return lambda: [k['body'] for a, k in calls if 'permissions' in a]
    try:
        dt.GWS = 'gws'
        perms = use({}); u = dt.make_doc('T', md); anyone = perms()
        perms = use({'share': 'domain:ex.com'}); dt.make_doc('T', md); domain = perms()
        perms = use({'share': 'none'}); dt.make_doc('T', md)
        expect('gdocs: Markdown as HTML; share anyone (default) / domain:<d> / none', u == 'https://docs.google.com/document/d/1AbC/edit'
           and calls[0][1]['upload'].endswith('r.doc.html') and anyone == [{'type': 'anyone', 'role': 'reader'}] and domain[0]['domain'] == 'ex.com' and not perms())
        use({}, lambda a: FILE if 'files' in a else {'error': 'insufficient permissions'})
        try:
            dt.make_doc('t', md); expect('gdocs: an unshared doc is refused', False)
        except SystemExit as e:
            expect('gdocs: an unshared doc is refused, one try (no retry on a permission error), the re-share command printed',
                   'not shared' in str(e) and 'share again: gws drive permissions create --params' in str(e) and len([a for a, k in calls if 'permissions' in a]) == 1 and getattr(e, 'doc', '').endswith('/1AbC/edit'))
        global SHARE_WAITS
        keep, SHARE_WAITS, tries = SHARE_WAITS, (0, 0, 0), []   # a Google 500 twice, then ok: shared on the third try
        use({}, lambda a: FILE if 'files' in a else (tries.append(1) or ({'error': {'code': 500, 'message': 'Internal Error'}} if len(tries) < 3 else {'id': 'anyoneWithLink'})))
        u5 = dt.make_doc('t', md); SHARE_WAITS = keep
        expect('gdocs: a share that fails with a 500 is retried with backoff until it passes', len(tries) == 3 and u5.startswith('https://docs.google.com/'))
        tmd = os.path.join(tmp, 'tbl.md')
        with open(tmd, 'w', encoding='utf-8') as fh:
            fh.write('# T\n| # | Steps | Expected |\n|---|---|---|\n| T1 | open | shown |\n')
        use({}); u2 = dt.make_doc('T', tmd, url='https://docs.google.com/document/d/1AbC/edit')
        up = [(a, k) for a, k in calls if 'update' in a]
        expect('gdocs: an update in place sends the new title too', up[0][1]['body'] == {'name': 'T'})
        html_up = open(up[0][1]['upload'], encoding='utf-8').read()
        expect('gdocs: an earlier link is updated in place (files.update, same id and link, no create / share); tables upload as HTML tables',
               u2 == 'https://docs.google.com/document/d/1AbC/edit' and len(up) == 1 and [a[2] for a, k in calls] == ['get', 'update'] and up[0][1]['params']['fileId'] == '1AbC'
               and '<b>Steps</b></th>' in html_up and '>T1</td>' in html_up)
        use({}); dt.make_doc('T', tmd, url='https://docs.google.com/document/d/1AbC/edit', tags=['wave-2'], old_tags=['wave-1'])
        expect('gdocs: task tags as Drive properties kit-tag-<tag> = 1, a tag gone since nulled', [k['body'] for a, k in calls if k.get('body')] == [{'name': 'T'}, {'properties': {'kit-tag-wave-1': None, 'kit-tag-wave-2': '1'}}])
        use({}, lambda a: {'raw': 'error: timed out after 120 s'} if len(calls) == 2 else FILE)
        u3 = dt.make_doc('T', tmd, url='https://docs.google.com/document/d/1AbC/edit')
        expect('gdocs: an in-place update that timed out is retried once with double the timeout, same link, no new doc',
               u3 == 'https://docs.google.com/document/d/1AbC/edit' and [a[2] for a, k in calls] == ['get', 'update', 'update']
               and calls[2][1].get('sec') == 2 * dt.net_sec() and not calls[1][1].get('sec'))
        use({}); dt.make_doc('T', dt.sample_run_doc(tmp))
        rh = open(calls[0][1]['upload'], encoding='utf-8').read()
        expect('gdocs: env runs fill the human doc rows: check ids, screenshot inline, JSON excerpt + link; a later NOT TESTED keeps a PASS',
               re.search(r'>T1</td>.*PASS \(V1, V2\)</td>.*<img [^>]*src="https://img/v1\.png".*GET /a -&gt; 200.*href="https://f/v2".*'
                         r'>T2</td>.*PASS \(stg V3\) · local: not tested \(T2\) — read-only</td>', rh, re.S) is not None)
        use({}); ev = dt.make_evidence('ev', [png])
        expect('gdocs evidence: a Drive folder, an image src per file', calls[0][1]['body']['mimeType'].endswith('folder') and ev['files']['g.png']['src'].endswith('id=1AbC'))
        for left, tries in (([{'id': 'OLD', 'md5Checksum': 'x'}], 2), ([{'id': 'GOT', 'webViewLink': 'https://d/GOT', 'md5Checksum': hashlib.md5(b'').hexdigest()}], 1)):
            ups = []
            use({}, lambda a: FILE if 'permissions' in a else {'files': left} if a[2] == 'list' else ups.append(1) or ({'raw': 'error: timed out after 120 s'} if len(ups) == 1 else {'id': 'NEW'}))
            ev = dt.make_evidence('ev', [png], folder='F1')
            expect(f'gdocs evidence: an upload that failed is looked for in the folder by content, else sent once more with double the time ({tries})',
                   len(ups) == tries and ev['files']['g.png']['id'] == ('GOT' if tries == 1 else 'NEW') and (tries == 1 or calls[-1][1].get('sec') == 2 * dt.net_sec()))
        ups = []
        use({}, lambda a: FILE if 'permissions' in a else ups.append(1) or {'id': f'U{len(ups)}', 'webViewLink': 'https://d/u'})
        dt.RCFG = {'share': 'none'}
        one = [dt.make_evidence('ev', [png], key='T9:gd-ev')['files']['g.png']['id'] for _ in range(2)]
        n0 = len(ups)
        with open(png, 'wb') as fh:
            fh.write(b'2')
        two = dt.make_evidence('ev', [png], key='T9:gd-ev')['files']['g.png']['id']
        expect('gdocs evidence by key: an unchanged file is not uploaded again, a changed one is', one[0] == one[1] and n0 == 2 and len(ups) == 3 and two != one[0])
    finally:
        dt.GWS, gws = real, gws0


def register(d):
    global dt
    dt = d
    d.ADAPTERS['report']['gdocs'] = {'publish': publish, 'evidence': evidence, 'selftest': selftest, 'tags': 'Drive properties kit-tag-<tag>'}
