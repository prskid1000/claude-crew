"""Task text gaps, track lines, kit key ids, task order and linked files (moved from task_items.py; task_items re-exports the names).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L18-83 task text · L86-102 track lines · L105-139 task ids · L142-256 order · L259-407 files"""
import contextlib, io, os, re
import os.path as osp

from _kit import tracker
from _kit.config import setting
from _kit.fmt import text_of as _s
from _kit.jsonio import read_state, update_task_index, write_state
from _kit.locks import locked
from _kit.paths import KITLIB, kit_path, task_file
from crafty.lib.task_items import (
    _d, _warn, is_bug_name, items_label, name_key, naming_on, set_task_tags, task_meta, task_template,
)


# ---- task text: the task template's gaps, legacy fill
def task_text_gaps(name, text, subtask=False, bug=False):
    """Return required section labels missing from task description (keeping Bug section rules distinct)."""
    if not _s(text).strip():
        return ['a description']
    if bug or is_bug_name(name):
        return []
    out = []
    for sec in task_template():
        if _s(sec.get('required')).lower() == 'subtask' and not subtask:
            continue
        if _s(sec.get('required')).lower() == 'false':
            continue
        alt = sec.get('alt')
        lb = '|'.join(re.escape(_s(x)) for x in [sec.get('label')] + (alt if isinstance(alt, list) else [alt]) if x)
        if not re.search(rf'(?im)^(?:\s*\d+[.)])?\W{{0,6}}(?:{lb})\b(?:\s+\w+){{0,2}}(?:\s*\([^)\r\n]*\))?\W{{0,3}}(?::|\s+[-–—]|\s*$)', _s(text)):
            out.append(_s(sec.get('label')))
    return out


def legacy_fill(text, gaps):
    """Derive missing sections from legacy Background / Summary / doc link text -> {Fill, Done, Text}."""
    d, fill = _s(text).replace('\r\n', '\n'), {}

    def first(rx):
        m = re.search(rx, d)
        return re.sub(r'\s*\n\s*', ' ', re.split(r'\n\s*\n', m.group('b'))[0]).strip() if m else ''
    bg = first(r'(?im)^\W{0,4}Background\W{0,3}[:\s]+(?P<b>[^\n#].*(?:\n(?!\s*\n|#|\*\*).*)*)') or first(r'(?im)^#+\s*Background\s*\n+(?P<b>(?:.|\n)+)')
    sm = first(r'(?im)^#+\s*Summary\s*\n+(?P<b>(?:.|\n)+)') or first(r'(?im)^\W{0,4}Summary\W{0,3}[:\s]+(?P<b>[^\n#].*(?:\n(?!\s*\n|#|\*\*).*)*)')
    lk = [f"- {m.group('n').strip()}: {m.group('u')}" for m in re.finditer(r'(?im)^\W{0,4}(?P<n>(?!Testing)[A-Za-z][\w ()-]{0,30}?):\W{0,3}\s*\[[^\]]*\]\((?P<u>https?://[^)\s]+)\)', d)]
    lk += list(dict.fromkeys(f'- MR: {m.group(1)}' for m in re.finditer(r'(?<![\w/])([\w.-]+!\d+)(?!\d)', d)))
    lbl = {'problem': bg, 'goal': sm}
    for sec in task_template():
        k, lb = _s(sec.get('key')), _s(sec.get('label'))
        if lb not in gaps:
            continue
        if k in ('problem', 'goal') and lbl[k]:
            fill[lb] = f'**{lb}:** {lbl[k]}'
        elif k == 'links' and lk:
            fill[lb] = f'**{lb}:**\n' + '\n'.join(lk)
        elif k == 'items':
            fill[lb] = f'**{lb}:** MRs'
    itl = items_label()
    if len(fill) == 1 and itl in fill:
        fill.pop(itl)   # Items alone: an owner's plain task, not an old spec
    return {'Fill': fill, 'Done': list(fill), 'Text': '\n\n'.join(fill.values())}


def resolve_legacy_gap(id, t, gap, file=''):
    """-> {Line, Gap, T}: the derived sections appended (file set: a dry run)."""
    t = _d(t)
    no = {'Line': [], 'Gap': list(gap or []), 'T': t}
    lg = legacy_fill(_s(t.get('description')), gap or [])
    if not lg['Done'] or any(g not in lg['Done'] for g in gap or []):
        return no
    if not file:
        try:
            tracker.set_description(id, f"{_s(t.get('description')).rstrip()}\n\n{lg['Text']}")
            tracker.clear_memo(id)
            no['T'] = tracker.get_task(id)
        except Exception as e:
            no['Line'] = f"TASKS LEGACY {id}: not written ({_s(e).split(chr(10))[0]})"
            return no
    no['Line'] = f"TASKS LEGACY {id}: {'would append' if file else 'appended'} {', '.join(lg['Done'])} derived from its Background / Summary / links (existing text kept)"
    no['Gap'] = []
    return no


# ---- track lines: ATTENTION / LAG lines a hold or a later status makes stale
def held_line(line, held):
    """Return True if text indicates a held subtask/item status line."""
    m = re.match(r'^(LAG|ATTENTION) (?P<tid>[^\s:]+):', _s(line), re.I)
    return bool(m and m.group('tid') in held and (re.match('^LAG', line, re.I) or re.search(r'no (testing-doc link)|task id not readable', line, re.I)))


def track_line_stale(line):
    """Return True if cached missing-doc ATTENTION notice is stale because task progressed."""
    m = re.match(r'^ATTENTION (?P<t>\S+): .*(no testing-doc link|task id not readable)', _s(line), re.I)
    if not m:
        return False
    try:
        st = _s(_d(tracker.get_task(m.group('t'))).get('status'))
    except Exception:
        st = ''
    return tracker.status_is(st, ['promoted', 'inTest', 'closed'])


# ---- task ids: a kit key -> the tracker's native id
_KEY_IDS = {}


def resolve_tracker_id(id, soft=False):
    """Resolve-TrackerId: a kit key -> the id a read of that keyed task recorded (cache task-keys.json), else refused."""
    ty = tracker.TYPE
    if ty in ('none', 'local') or not re.match(r'^[A-Z]{2,6}-[A-Z]{2,6}-\d{2,}$', _s(id)):
        return id
    m = _d(read_state(osp.join(kit_path('cache', create=True), 'task-keys.json')))
    if m.get(id):
        return _s(m[id])
    if soft:
        return id
    raise RuntimeError(f"tracker ({ty}): {id} is a kit key, not a {ty} task id: pass the native id (the task URL's id; its description's kit table names {id})")


def save_tracker_key(task):
    """Save-TrackerKey: a keyed task read -> key: native id (once per process)."""
    from _kit.log import write_log
    task = _d(task)
    ky = (task_meta(_s(task.get('description'))).get('key') or name_key(_s(task.get('name')))) if task.get('name') else ''
    tid = _s(task.get('id'))
    if not ky or not tid or tid == ky or _KEY_IDS.get(ky) == tid:
        return
    f = osp.join(kit_path('cache', create=True), 'task-keys.json')
    _KEY_IDS[ky] = tid
    try:
        with locked(f):
            m = _d(read_state(f))
            if m.get(ky) != tid:
                m[ky] = tid
                write_state(f, m)
    except Exception as e:
        write_log('calls', 'task-keys', {'key': ky, 'error': str(e)})


# ---- order: waits-on links and wave tags (owner 2026-11-23)
def set_task_order(task, waits_on, wave='', off=()):
    """Persist task dependencies/wave via native tracker order or `<!-- kit:order -->` section. off: ids it no longer waits on
    (the other links and the wave stay)."""
    off = [x for x in (_s(w).strip() for w in off or []) if x]
    nat, wave, left, odd, had = [], _s(wave).strip(), [], [], []
    if off:
        tracker.clear_memo(task)
        now = task_waits_on(task)
        had = now['waitsOn']
        odd = [x for x in off if x not in had]
        waits_on, wave = [*now['waitsOn'], *(waits_on or [])], wave or now['wave']
    waits_on = list(dict.fromkeys(x for x in (_s(w).strip() for w in waits_on or []) if x and x != task and x not in off))
    if off and tracker.tr_can('dependencies'):
        try:
            left = [x for x in tracker.tr_a('dependencies', {'id': task, 'on': [], 'off': off}) or [] if x in off]
        except Exception as e:
            _warn(f'tracker dependencies off {task} failed ({e})')
            left = off
    m = re.search(r'(\d+)\s*$', wave)
    if naming_on() and m:
        wave = f'wave-{m.group(1)}'   # "<brief> wave 2" -> wave-2
    if waits_on and tracker.tr_can('dependencies'):
        try:
            tracker.tr_a('dependencies', {'id': task, 'on': waits_on})
            nat.append('links')
        except Exception as e:
            _warn(f'tracker dependencies on {task} failed ({e}): a Waits on line instead')
    if wave and naming_on():
        try:
            set_task_tags(task, [f'wave={wave}'])
            nat.append('tag')
        except Exception as e:
            _warn(f'tracker tags on {task} failed ({e}): a Wave line instead')
    elif wave and tracker.tr_can('labels'):
        try:
            tracker.tr_a('labels', {'id': task, 'add': [f'Wave: {wave}']})
            nat.append('tag')
        except Exception as e:
            _warn(f'tracker labels on {task} failed ({e}): a Wave line instead')
    ln = ([f"**Waits on:** {', '.join(waits_on)}"] if waits_on and 'links' not in nat else []) + ([f'**Wave:** {wave}'] if wave and 'tag' not in nat else [])
    if ln or off:
        tracker.clear_memo(task)
        tk = _d(tracker.get_task(task))
        if not tk.get('name'):
            raise RuntimeError(f'tracker read of {task} failed')
        nd = tracker.set_desc_section(tk.get('description'), 'order', '\n'.join(ln), '') if ln or '<!-- kit:order -->' in _s(tk.get('description')) else _s(tk.get('description'))
        if nd.lower() != _s(tk.get('description')).replace('\r\n', '\n').lower():
            tracker.set_description(task, nd)
    if not tracker.DRY:
        update_task_index(task, lambda x: x.__setitem__('order', {'waitsOn': waits_on, 'wave': wave}))
    how = ' + '.join(([f"native {', '.join(nat)}"] if nat else []) + (['description'] if ln else []))
    still = f"; still linked, remove by hand in the tracker: {', '.join(left)}" if left else ''
    still += f"; not linked: {', '.join(odd)} (it waits on: {', '.join(had) or 'nothing'})" if odd else ''
    return f"order of {task}: waits on {', '.join(waits_on) if waits_on else 'nothing'}{f' · {wave}' if wave else ''} ({how}){still}"


def task_waits_on(id, tk=None):
    """Read waitsOn list and wave tag for a task -> {waitsOn, wave}."""
    tk = _d(tk if tk is not None else tracker.get_task(id))
    ix = _d(_d(read_state(task_file(id))).get('order'))
    m = re.search(r'(?s)<!-- kit:order -->\n(.*?)\n<!-- /kit:order -->', _s(tk.get('description')).replace('\r\n', '\n'))
    sec = m.group(1) if m else ''
    w = list(tracker.tr_a('dependencies', {'id': id, 'on': []}) or []) if tracker.tr_can('dependencies') else []
    w += list(ix.get('waitsOn') or [])
    mw = re.search(r'(?m)^\*\*Waits on:\*\* (.+)$', sec, re.I)
    w += re.split(r',\s*', mw.group(1)) if mw else []
    mv = re.search(r'(?m)^\*\*Wave:\*\* (.+)$', sec, re.I)
    return {'waitsOn': list(dict.fromkeys(x for x in (_s(y).strip() for y in w) if x)),
            'wave': _s(ix['wave']) if ix.get('wave') else (mv.group(1).strip() if mv else '')}


def task_order(parent):
    """Compute topological wave groups for a parent's subtasks (Kahn) plus CYCLE/MISSING/OUTSIDE diagnostics."""
    tracker.clear_memo(parent)
    pt = _d(tracker.get_task(parent))
    if not pt.get('name'):
        raise RuntimeError(f'tracker read of {parent} failed')
    info = {}
    for k in dict.fromkeys(_s(_d(s).get('id')) for s in pt.get('subtasks') or []):
        if not k:
            continue
        tk = _d(tracker.get_task(k))
        o = task_waits_on(k, tk)
        info[k] = {'id': k, 'name': _s(tk.get('name')), 'waitsOn': o['waitsOn'], 'label': o['wave'], 'wave': 0}
    left, n = list(info), 0
    while left:
        ready = [t for t in left if not any(w in left for w in info[t]['waitsOn'])]
        if not ready:
            break
        n += 1
        for r in ready:
            info[r]['wave'] = n
            left.remove(r)
    flags = [f"CYCLE: {', '.join(left)} wait on each other: remove one link (tracker order {parent} -Apply a file whose task entry has \"off\": [<id>])"] if left else []
    if len(info) > 1 and not any(t['waitsOn'] for t in info.values()):
        flags.append(f'MISSING: no task under {parent} waits on another: all {len(info)} look parallel (tracker order {parent} -Apply <brief>.order.json)')
    for t in info.values():
        flags += [f"OUTSIDE: {t['id']} waits on {d} (not under {parent})" for d in t['waitsOn'] if d not in info]
        m = re.search(r'(\d+)\s*$', t['label'])
        if m and int(m.group(1)) > 1 and not t['waitsOn']:
            flags.append(f"MISSING: {t['id']} is labelled {t['label']} but waits on nothing")
    return {'parent': parent, 'tasks': list(info.values()), 'waves': n, 'flags': flags}


def format_task_order(order):
    """one row per wave (its tasks run in parallel), then the flags -> lines."""
    from _kit.markdown import md_table
    groups = {}
    for t in order.get('tasks') or []:
        groups.setdefault(int(t.get('wave') or 0), []).append(t)
    rows = [[str(w) if w else 'cycle', '; '.join(f"{t['id']} {t['name']}".strip() for t in g), ', '.join(dict.fromkeys(x for t in g for x in t['waitsOn']))]
            for w, g in sorted(groups.items())]
    tb = md_table(['Wave', 'Tasks (parallel)', 'Waits on'], rows)
    return (tb.split('\n') if isinstance(tb, str) else list(tb)) + list(order.get('flags') or [])


# ---- files: code a task's text links (tracker attach), images its description holds (tracker images)
_CODE = {'ok': '', 'passed': set()}


def code_ok(why):
    """Validate owner's explicit 'paste it in' override token permitting raw code in a single post (logged)."""
    _CODE['ok'] = _s(why)


def assert_code(kind, text, ref='', target='tracker'):
    """docs.<kind>.code on a tracker text (code lives in the repo or a linked file); raises on code."""
    from _kit.log import write_log
    from _kit.os_ import prose_check
    if not _s(text).strip():
        return
    ck = f'{kind}|{target}|{hash(text)}|{len(text)}'
    if ck in _CODE['passed']:
        return
    if _CODE['ok']:
        write_log('calls', 'code-override', {'kind': kind, 'target': target, 'ref': ref, 'why': _CODE['ok']})
        _CODE['ok'] = ''
        _CODE['passed'].add(ck)
        return
    with contextlib.redirect_stderr(io.StringIO()):
        cf = prose_check(kind or 'comment', text=text, target=target, code_only=True)
    from _kit.os_ import prose_unrun
    if why := prose_unrun(cf):
        raise RuntimeError(f'{target} text refused: {why}')
    if cf:
        raise RuntimeError(f"{target} text refused: {'; '.join(_s(x) for x in cf)} (an owner's explicit \"paste it in\": -CodeOk '<their words>', logged)")
    _CODE['passed'].add(ck)


def send_code_file(id, file, text=''):
    """tracker attach <task> <file>: docs.codeSink attach | drive | none; tracker.attach_or_link falls back to Drive, then a text comment."""
    if not osp.isfile(file):
        raise RuntimeError(f'tracker attach: no such file {file}')
    sink, leaf = _s((tracker.hook('get_step') or setting)('docs.codeSink')), osp.basename(file)
    if sink == 'none':
        raise RuntimeError(f'tracker attach refused: docs.codeSink none: keep {leaf} in the repo and link it')
    r = tracker.attach_or_link(id, file, text, 'comment-code', native=sink == 'attach')
    msg = {'attached': f'attached {leaf} to {id}', 'drive': f'attached {leaf} to {id} via Drive (comment links it)'}.get(r['how'], f"{leaf} not attached to {id} ({r['why']}): comment posted")
    return f'dry run: would have {msg}; nothing uploaded' if tracker.DRY else msg


def tracker_image_file(url, file, auth=None, auth_rx='^$', follow_rx='^$'):
    """Get-TrackerImageFile: one image GET; auth only to an https host matching auth_rx; one redirect followed to follow_rx -> {code, type} / {why}."""
    import urllib.error, urllib.parse, urllib.request
    from _kit.net import net_timeout

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    def get(u, h):
        op = urllib.request.build_opener(_NoRedirect)
        try:
            w = op.open(urllib.request.Request(u, headers=h or {}), timeout=net_timeout())
        except urllib.error.HTTPError as e:
            w = e
        with open(file, 'wb') as fh:
            fh.write(w.read() or b'')
        return {'code': int(getattr(w, 'status', None) or getattr(w, 'code', None) or 0),'type': _s(w.headers.get('Content-Type')), 'to': _s(w.headers.get('Location'))}
    ux = urllib.parse.urlparse(_s(url))
    if ux.scheme not in ('http', 'https') or not ux.netloc:
        return {'why': f'a relative image path ({url}): the tracker adapter cannot resolve it; open the task in the tracker'}
    try:
        r = get(url, (auth or {}) if ux.scheme == 'https' and re.search(auth_rx, ux.netloc, re.I) else {})
        lx = urllib.parse.urlparse(urllib.parse.urljoin(url, r['to'])) if 300 <= r['code'] < 400 and r['to'] else None
        if lx and lx.scheme == 'https' and re.search(follow_rx, lx.netloc, re.I):
            r = get(lx.geturl(), {})
        return {'code': r['code'], 'type': r['type']}
    except Exception as e:
        return {'why': f'GET {ux.hostname} failed: {e}'}


def save_tracker_images(id):
    """Save-TrackerImages: tracker images <task>: inline images (+ the adapter's images verb) -> evidence/<task>/<task>-img-<n>.<ext> rows."""
    from _kit.paths import slug
    t = _d(tracker.get_task(id))
    if not t.get('name'):
        raise RuntimeError(f'tracker images: task {id} not found (UNKNOWN)')
    urls = [m.group(1) or m.group(2) for m in re.finditer(r'!\[[^\]]*\]\(((?:https?://|/)[^)\s]+)|<img[^>]+src="((?:https?://|/)[^"]+)"', _s(t.get('description')))]
    if tracker.tr_can('images'):
        try:
            urls += list(tracker.tr_a('images', {'id': id}) or [])
        except Exception as e:
            _warn(f'tracker images: {tracker.TYPE} attachment list failed ({e}); inline images only')
    d = osp.join(kit_path('evidence'), slug(id))
    os.makedirs(d, exist_ok=True)
    rows = []
    for n, u in enumerate(dict.fromkeys(x for x in urls if x), 1):
        m = re.search(r'\.(png|jpe?g|gif|webp)(?:\?|$)', u, re.I)
        f = osp.join(d, f"{slug(id)}-img-{n}{'.' + m.group(1) if m else '.png'}")
        if tracker.tr_can('image'):
            try:
                r = _d(tracker.tr_a('image', {'id': id, 'url': u, 'file': f}))
            except Exception as e:
                r = {'why': str(e)}
        else:
            r = tracker_image_file(u, f)
        hd = open(f, 'rb').read(12) if osp.isfile(f) else b''
        img = len(hd) >= 4 and (hd[:2] == b'\x89P' or hd[:2] == b'\xff\xd8' or hd[:2] == b'GI' or (len(hd) >= 12 and hd[8:10] == b'WE'))
        if not img and osp.isfile(f):
            os.remove(f)
        code = int(r.get('code') or 0)
        why = '' if img else r.get('why') or (f"the host answered a sign-in page (HTTP {r.get('code')}, {r.get('type')}): it does not accept the tracker's API token for {urllib_host(u)}; open the task in a browser logged in, or attach the image as a file"
                                               if 300 <= code < 400 or 'html' in _s(r.get('type')).lower() else f"no image (HTTP {r.get('code')}, {r.get('type')})")
        rows.append({'url': u, 'file': f if img else '', 'why': why})
    return rows


FILE_LINK = r'\[([^\]]*)\]\((https?://(?:[^)\s]*/(?:uploads|user-attachments/(?:files|assets))/|uploads\.linear\.app/|[\w.-]+\.githubusercontent\.com/)[^)\s]+)\)'   # an upload, never an MR / task / doc link


def tracker_files(id, save=False):
    """tracker files <task> [-Save]: attachments (the adapter's files verb; it fails or lists none: upload links in the description
    and comment text) -> [{name, url, comment}], -Save: each into evidence/<task>/<task>-file-<n>-<name> (+ file / why; a sign-in page is never kept)."""
    from _kit.paths import slug
    rows = []
    if tracker.tr_can('files'):
        try:
            rows = [_d(r) for r in tracker.tr_a('files', {'id': id}) or []]
        except Exception as e:   # a token without the attachment scope: the text links still list
            _warn(f'tracker files: {tracker.TYPE} attachment list failed ({e}); upload links in the text only')
    if not rows:
        texts = [{'id': '', 'text': _d(tracker.get_task(id)).get('description')}] + list(map(_d, tracker.get_comments(id) or []))
        rows = [{'name': m.group(1), 'url': m.group(2), 'comment': _s(c.get('id'))} for c in texts for m in re.finditer(FILE_LINK, _s(c.get('text')))]
    if not save:
        return rows
    d = osp.join(kit_path('evidence'), slug(id))
    os.makedirs(d, exist_ok=True)
    for n, r in enumerate(rows, 1):
        f = osp.join(d, f"{slug(id)}-file-{n}-{re.sub(r'[^A-Za-z0-9._-]+', '-', _s(r.get('name')))[-60:] or 'x'}")
        try:
            g = _d(tracker.tr_a('image', {'id': id, 'url': r.get('url'), 'file': f})) if tracker.tr_can('image') else tracker_image_file(r.get('url'), f)
        except Exception as e:
            g = {'why': str(e)}
        page = 'html' in _s(g.get('type')).lower() and not re.search(r'\.html?$', _s(r.get('name')), re.I)
        ok = osp.isfile(f) and not g.get('why') and 200 <= int(g.get('code') or 0) < 300 and not page
        if not ok and osp.isfile(f):
            os.remove(f)
        r.update(file=f if ok else '', why='' if ok else g.get('why') or f"HTTP {g.get('code')} {g.get('type')}: open the task in a logged-in browser")
    return rows


def urllib_host(u):
    import urllib.parse
    return urllib.parse.urlparse(u).hostname or ''
