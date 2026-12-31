# video_doc.py: video.py's analysis doc: vidy's analysis JSON + the index's keyframes -> one Markdown doc (templates.md "video-analysis"),
# published through reports.type and linked on the item (tracker task, MR / PR) per media.vidy.docTarget / media.vidy.attach.
# Usage: video.py runs it in its own namespace (_part('doc')): video's names are its names; never imported or run alone.
# Its verb stays in video.py: doc. Exit codes: none (video.py's).
# Sections: L8-205 doc
from pathlib import Path
import kitbag   # already loaded by video.py's CFG
# ---- doc: render (any recording: bug report, demo, walkthrough, test run, how-to, meeting), screenshots, publish, link
DOC_KIND = 'video-analysis'
CONTEXT_ROWS = (('kind', 'Video kind'), ('product', 'Product / app'), ('environment', 'Environment'), ('location', 'Location (URL or screen)'),
                ('recorded', 'Recorded (who / when)'), ('item', 'Linked item'))
CALL = run   # tests stub the kit commands (tracker, host, report adapters)

def doc_dir(key):
    ix = ix_dir(key)
    if not ix:
        raise FileNotFoundError(f'no index for {key}: run pokey.py evidence index <link> first')
    return osp.join(ix, 'doc')

def keyframe_image(key, ref, t, out):
    """A whole-screen picture of keyframe ref: its full keyframe file, or (a delta: only crops in the index) the cached file's frame
    at its time; None when neither exists. Never a new read of the video by an agent: one frame decoded by the script."""
    ix = ix_dir(key)
    det = load_json(osp.join(ix, 'detect.json')) or {}
    fj = load_json(osp.join(key_dir(key), 'fetch.json')) or {}
    if fj.get('kind') == 'image':
        return fj.get('file')
    k = next((x for x in det.get('keyframes') or [] if x.get('ref') == ref), None) if ref else None
    if k and k.get('file') and not k.get('base') and osp.isfile(k['file']):
        return k['file']
    at = k['t'] if k else (parse_time(t) if t not in (None, '') else None)
    if at is None or not fj.get('file') or not osp.isfile(fj['file']):
        return k.get('file') if k and k.get('file') and osp.isfile(k['file']) else None
    fr = grab(fj['file'], float(at))
    return save_jpeg(fr, osp.join(out, f"{ref or 't'}-{int(round(float(at) * 100)):06d}.jpg"), VIDY_EDGE) if fr is not None else None

def mark_frame(path, box, out):
    """The failure frame with box (fractions x0,y0,x1,y1) outlined in red, and a crop around it -> (marked, crop); no box -> (path, None)."""
    if not box or len(box) != 4:
        return path, None
    import cv2
    img = imread(path)
    if img is None:
        return path, None
    h, w = img.shape[:2]
    x0, y0, x1, y1 = [int(round(float(v) * s)) for v, s in zip(box, (w, h, w, h))]
    base = osp.join(out, osp.splitext(osp.basename(path))[0])
    pad = max(16, int(0.05 * max(w, h)))
    crop = img[max(0, y0 - pad):min(h, y1 + pad), max(0, x0 - pad):min(w, x1 + pad)].copy()
    cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 255), max(2, w // 400))
    marked = save_jpeg(img, base + '-marked.jpg', VIDY_EDGE)
    return marked, (save_jpeg(crop, base + '-crop.jpg', VIDY_EDGE) if crop.size else None)

def _quote(text, n=600):
    """Verbatim screen text as one quoted line (lines joined by ' / '): exact, never reworded; clipped past n chars with '…'."""
    return '> ' + clip(' / '.join(l.strip() for l in str(text or '').splitlines() if l.strip()), n)

def _cell(s):
    return re.sub(r'\s*\n\s*', ' / ', str(s or '')).replace('|', '\\|').strip()

def finding_rows(spec, refs=()):
    """Each finding as (m:ss, ref, mark, text); one without a time, a frame or a mark is refused: its reader opens that frame."""
    rows = []
    for i, f in enumerate(spec.get('findings') or [], 1):
        f = f if isinstance(f, dict) else {'text': f}
        miss = [k for k in ('t', 'ref', 'text') if f.get(k) in (None, '')] + ([] if f.get('mark') in ('seen', 'guessed') else ['mark'])
        if miss:
            raise ValueError(f'analysis spec: finding {i} lacks {", ".join(miss)}: {{t, ref, mark: seen | guessed, text}}')
        if refs and f['ref'] not in refs:
            raise ValueError(f"analysis spec: finding {i}: no keyframe {f['ref']} in the index")
        rows.append((mmss(parse_time(f['t'])), f['ref'], f['mark'], f['text']))
    return rows

def render_doc(key, spec, out):
    """vidy's analysis spec -> (Markdown, [image paths]). Optional sections (failure points, task vs video, reproduction, open
    questions) are left out when empty; context rows too. Screen text is copied, never reworded."""
    fj = load_json(osp.join(key_dir(key), 'fetch.json')) or {}
    ixj = load_json(osp.join(ix_dir(key), 'index.json')) or {}
    vi = load_json(osp.join(ix_dir(key), 'vision.json')) or {}
    meta, ctx, imgs = fj.get('meta') or {}, dict(spec.get('context') or {}), []
    text_of = {x['ref']: x.get('text') or '' for x in vi.get('items') or []}
    os.makedirs(out, exist_ok=True)
    ans = ' '.join(str(spec.get('answer') or '').split())
    if not ans:
        raise ValueError('analysis spec: "answer" (what the video shows, one or two lines) is required')
    if not spec.get('findings'):
        raise ValueError('analysis spec: "findings" (one or more key points) is required')
    title = str(spec.get('title') or '').strip() or clip(ans, 80)
    ctx.setdefault('recorded', ' · '.join(str(meta[k]) for k in ('date', 'capturedOn', 'browser', 'os', 'screen') if meta.get(k)))
    md = [f'# Video analysis: {title}', '', f'**Result:** {ans}', '', '## Context', f"- **Source:** {fj.get('link') or ctx.get('source') or key}"]
    md += [f'- **{label}:** {_cell(ctx[k])}' for k, label in CONTEXT_ROWS if str(ctx.get(k) or '').strip()]
    dur = float(ixj.get('duration') or 0)
    md += [f"- **Length:** {mmss(dur)} · {len(vi.get('items') or [])} keyframes read"] if dur else []
    md += ['', '## Timeline', '| Time | Screenshot | Action | Screen text | Outcome |', '|---|---|---|---|---|']
    for s in spec.get('timeline') or []:
        p = keyframe_image(key, s.get('ref'), s.get('t'), out)
        imgs += [p] if p else []
        shot = f"![{s.get('ref') or mmss(parse_time(s.get('t', 0)))}]({Path(p).as_posix()})" if p else 'no frame'
        md.append(f"| {mmss(parse_time(s.get('t', 0)))} | {shot} | {_cell(s.get('action'))} | {_cell(clip(s.get('screen') or text_of.get(s.get('ref'), ''), 300))} | {_cell(s.get('outcome'))} |")
    fails = spec.get('failures') or []
    if fails:
        md += ['', '## Failure points']
        for f in fails:
            md += ['', f"### {mmss(parse_time(f.get('t', 0)))} {_cell(f.get('what'))}"]
            p = keyframe_image(key, f.get('ref'), f.get('t'), out)
            if p:
                marked, crop = mark_frame(p, f.get('box'), out)
                imgs += [x for x in (marked, crop) if x]
                md += [f'![{f.get("ref") or "frame"} marked]({Path(marked).as_posix()})'] + ([f'![{f.get("ref") or "frame"} crop]({Path(crop).as_posix()})'] if crop else [])
            for e in f.get('errors') or []:
                src = str(e.get('source') or 'ui')
                md += [f"**{'UI' if src.lower() == 'ui' else src.capitalize()}:**", _quote(e.get('text'))]
    md += ['', '## Key points'] + [f'- {t} {ref}, {mark}: {_cell(x)}' for t, ref, mark, x in finding_rows(spec, {k.get('ref') for k in (load_json(osp.join(ix_dir(key), 'detect.json')) or {}).get('keyframes') or []})]
    mism = spec.get('mismatches') or []
    if mism:
        md += ['', '## Task vs video', '| Task says | Video shows |', '|---|---|'] + [f"| {_cell(m.get('task'))} | {_cell(m.get('video'))} |" for m in mism]
    if spec.get('steps'):
        md += ['', '## Reproduction'] + [f'{n}. {_cell(x)}' for n, x in enumerate(spec['steps'], 1)]
    if spec.get('questions'):
        md += ['', '## Open questions'] + [f'- {_cell(x)}' for x in spec['questions']]
    unread = len(vi.get('pending') or [])
    md += ['', '## Confidence', f"**{spec.get('confidence') or 'low'}**" + (f": {_cell(spec['why'])}" if spec.get('why') else '')
           + (f' · {unread} keyframes unread' if unread else '')]
    return '\n'.join(md) + '\n', list(dict.fromkeys(imgs))   # a frame used twice is hosted once

def _kit_cmd(script, *args):
    """A kit command's (exit code, stdout, stderr): the tracker, host and report adapters run behind it (tests stub CALL); results
    come from stdout only (a stderr warning is never a link)."""
    r = CALL([sys.executable, '-X', 'utf8', osp.join(KIT, 'kitlib', 'crafty', script), *[str(a) for a in args]], timeout=600)   # param-ok: hang bound
    return r.returncode, (r.stdout or ''), (r.stderr or '')

def publish_doc(key, md, imgs, title, item='', mr=''):
    """The doc per media.vidy.docTarget (report: reports.type through devtools.py evidence + doc; file: the Markdown path), then linked
    per media.vidy.attach (item: the tracker task and / or MR given; none: the link only) -> {doc, tracker, mr} lines."""
    target, attach = str(CFG['vidy'].get('docTarget') or 'report'), str(CFG['vidy'].get('attach') or 'item')
    kind = f'{DOC_KIND}-{key[:8]}'   # one doc per video: a task's second video never replaces the first
    res, scope = {'doc': md}, f"{item or key}:{kind}"
    last = lambda o: (o.strip().splitlines() or [''])[-1].strip()
    if target == 'report':
        text = open(md, encoding='utf-8').read()
        if imgs:   # images hosted where the report adapter keeps evidence; the doc then shows them inline
            rc, o, _ = _kit_cmd('devtools.py', 'evidence', f'{title} frames', '--key', scope, *imgs)
            try:
                files = json.loads(last(o)).get('files') or {} if rc == 0 else {}
            except (ValueError, AttributeError):
                files = {}
            lost = []
            for p in imgs:
                src = (files.get(osp.basename(p)) or {}).get('src') or (files.get(osp.basename(p)) or {}).get('link')
                lost += [] if src else [osp.basename(p)]
                text = text.replace(f'({Path(p).as_posix()})', f'({src})') if src else text
            if lost:
                res['pictures'] = f"not uploaded (exit {rc}), nobody else can open them: {', '.join(lost)}; run the same doc command again"
            with open(md, 'w', encoding='utf-8') as fh:
                fh.write(text)
        rc, o, e = _kit_cmd('devtools.py', 'doc', title, md, '--key', scope)
        if rc or not last(o):
            res['error'] = f'doc not published (exit {rc}): {clip(e or o, 300)}; the Markdown stays at {md}'
        else:
            res['doc'] = last(o)
    if attach == 'none':
        return dict(res, failed='pictures') if res.get('pictures') else res
    url = re.match(r'https?://', res['doc']) is not None
    line = f"Video analysis: {res['doc'] if url else osp.basename(md)}"   # templates.md comment-video; the doc's title names the video
    bad = [k for k in ('error', 'pictures') if res.get(k)]
    if item:
        rc, o, e = _kit_cmd('crafty.py', 'tracker', 'comment', item, '-Kind', 'comment-video', line) if url else \
            _kit_cmd('crafty.py', 'tracker', 'attach', item, res['doc'], '-Text', 'Video analysis')   # attach: a Drive link, else the attachment (tracker.attach_or_link)
        res['tracker'] = f"{item}: {'linked' if url else 'attached'}" if rc == 0 else f'{item}: not linked (exit {rc}): {clip(e or o, 200)}'
        bad += ['tracker'] if rc else []
    if mr:   # a note on the MR / PR (git-host mr.note, else a body line); a local file is no link its readers can open
        rc, o, e = _kit_cmd('devtools.py', 'note', mr, line) if url else (1, '', 'the doc is a local file (media.vidy.docTarget file)')
        res['mr'] = f'{mr}: linked' if rc == 0 else f'{mr}: not linked: {clip(e or o, 200)}'
        bad += ['mr'] if rc and url else []
    if bad:
        res['failed'] = ', '.join(bad)
    return res

def v_doc(key):
    """CLI handler for `evidence doc <key> --file <analysis.json> [--item <task>] [--mr <url>] [--prose-ok "<why>"]`."""
    if not arg('--file'):
        raise Usage('evidence doc: <key> --file <analysis.json> are required (the spec: templates.md "Video analysis doc")')
    spec = load_json(arg('--file'))
    if not isinstance(spec, dict):
        raise ValueError(f"{arg('--file')}: one JSON object is required (answer, context, timeline, ...)")
    out = doc_dir(key)
    text, imgs = render_doc(key, spec, out)
    md = osp.join(out, 'analysis.md')
    with open(md, 'w', encoding='utf-8') as fh:
        fh.write(text)
    kinds, banned = kitbag.writing_standards(KIT)
    from _kit.os_ import PROSE_UNRUN, prose_unrun
    found = kitbag.prose_check(DOC_KIND, text, kinds[DOC_KIND], banned) if DOC_KIND in kinds else [] if kinds else [f'{PROSE_UNRUN}: templates.md "Writing standards" not read']
    if found and not arg('--prose-ok'):
        if why := prose_unrun(found):
            print(f'doc not published: {why}; draft: {md}')
            return 1
        print('\n'.join([f'[prose] {DOC_KIND}: {f}' for f in found] + [f'doc not published: rewrite {arg("--file")} (same facts), or --prose-ok "<why>"; draft: {md}']))
        return 1
    title = text.split('\n', 1)[0].lstrip('# ').strip()
    res = publish_doc(key, md, imgs, title, arg('--item') or '', arg('--mr') or '')
    save_json(osp.join(out, 'published.json'), dict(res, at=time.strftime('%Y-%m-%d %H:%M')))
    build(key)   # the index head names the doc
    print('\n'.join(f'{k}: {v}' for k, v in res.items()))
    return 1 if res.get('error') or res.get('failed') else 0
