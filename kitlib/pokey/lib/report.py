"""pokey report: the QA report as Markdown (formats/qa-report.json, tracker comments, report.md) and styled HTML for Google Docs import.
Usage: import from pokey.lib.finalize (no CLI). Exit codes: none (library).
Sections: L10-150 names · L153-352 markdown · L355-509 html"""
import html as _html, json, os.path as osp, re
from urllib.parse import urlparse

from pokey.lib.common import core, num


# ---- names: evidence names, captions, verify text (SKILL.md "Evidence"; lib/browser.py compiles it)
EVIDENCE_NAME = (r'^(?:[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-[A-Za-z]*\d+[a-z]?(_verify(_\d{2}m?)?|_\d{2}m?)_[a-z0-9]+([-._][a-z0-9]+)*|'
                 r'[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*)\.(jpe?g|png|json|log|mp4|pdf|csv|txt|html|xlsx?|jsonl|ndjson)$')
EVIDENCE_EXT = r'^\.(jpe?g|png|json|jsonl|ndjson|log|csv|txt|pdf|mp4|html|xlsx?)$'   # types finalize publishes


def ps(v):
    """A value as the former shell interpolates it ("$v")."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, float):
        return num(v)
    if isinstance(v, list):
        return ' '.join(ps(x) for x in v)
    return str(v)


def items(v):
    """@($x | Where-Object { $_ }): a list without empty values (a scalar -> [it])."""
    return [x for x in (v if isinstance(v, list) else [v]) if x not in (None, '', False, 0, [])]


def task_link(tid):
    """TaskLink: the tracker URL of a task, else the id."""
    fn = core('tracker', 'url')
    try:
        return fn(tid) if fn else str(tid)
    except Exception:
        return str(tid)


def caption(file):
    """'F2-T4_02_after-edit.jpeg' -> 'After edit'."""
    m = re.match(r'^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-[A-Za-z]*\d+[a-z]?(_verify)?(_\d{2}m?)?_(.+)\.\w+$', file)
    if not m:
        return file
    c = re.sub(r'[-_]', ' ', m.group(3)).strip()
    if not c:
        return file   # an odd name never crashes
    return c[0].upper() + c[1:] + (' (independent re-test)' if m.group(1) else '')


def img_width(f):
    """Phone shots render narrow."""
    return 260 if re.search(r'\.png$', f, re.I) or re.search(r'(?i)(^|[_-])(app|phone|mobile|emulator)([_.-])|-L\d+_', f) else 600


def verify_status(v):
    """verify = '<status> | <re-test> | <note audit>' (testy.js vJoin) -> the status, '' for a long or note-audit first part."""
    s = ps(v).split(' | ', 1)[0].strip()
    return '' if re.match(r'^Note audit', s, re.I) or len(re.split(r'\s+', s)) > 6 else s


def note_full(d, c, field):
    """A fitted note ends '(full text: <file>)': the content guards read that file, never the cut field."""
    t = ps(c.get(field))
    m = re.search(r'\(full text: (?P<f>[^)\\/]+\.txt)\)$', t)
    nf = f'{d}/evidence/{m.group("f")}' if m else None
    if nf and osp.isfile(nf):
        with open(nf, encoding='utf-8-sig') as h:
            return h.read()
    return t


def verify_file(code, c):
    """verify > 20 words (sentence cap 25): its own evidence file name."""
    if len([w for w in re.split(r'\s+', ps(c.get('verify'))) if w]) > 20:
        return f"{code}-{re.sub(r'[^A-Za-z0-9-]', '', ps(c.get('id')))}_verify_retest.txt"
    return None


def note_bullets(cs, text_of):
    """Notes bullets: checks with the same re-test / note-audit text (their own split id aside: K1 -> K1n) share one bullet."""
    groups = {}
    for c in cs:
        cid, t = ps(c.get('id')), text_of(c)
        groups.setdefault(re.sub(rf'(?<![\w-]){re.escape(cid)}(?=n\d*(?![\w-]))', '\x00', t) if cid else t, []).append(cid)
    return [f"**{_md_esc(', '.join(ids))}** re-test / note audit: " + re.sub('\x00(n\\d*)', lambda m: ', '.join(i + m.group(1) for i in ids), k)
            for k, ids in groups.items()]


NT_MIN_WORDS = 6   # a NOT_TESTED env_fix shorter than this names no exact blocker (owner 2026-12-07)


def nt_blocker(c):
    """A NOT_TESTED check's exact blocker and unblock: env_fix, else observed (step tags and the full-text pointer cut)."""
    t = ps(c.get('env_fix')).strip() or ps(c.get('observed')).strip()
    return re.sub(r'\s+', ' ', re.sub(r'\[S\d+\]\s*|\s*\(full text: [^)]*\)\s*$', '', t)).strip()


def nt_reason(c, words=25):
    """'<id> <screen> (<cause>): <blocker>' for owner asks, keptOpen, tracker comments and reports; the blocker capped at words."""
    w = nt_blocker(c).split()
    why = ' '.join(w[:words]) + (' …' if len(w) > words else '') if w else 'no blocker recorded'
    cause = f" ({ps(c.get('cause'))})" if c.get('cause') else ''
    return f"{ps(c.get('id'))} {ps(c.get('screen'))}{cause}: {why}"


def nt_reasons(checks, budget=70):
    """Every NOT_TESTED check's reason (a list); the checks share the word budget so one ask or comment stays in its limit."""
    nts = [c for c in checks if isinstance(c, dict) and ps(c.get('result')).upper() == 'NOT_TESTED']   # any case, as finalize counts them
    return [nt_reason(c, max(8, budget // len(nts))) for c in nts] if nts else []


def nt_question(task, n, why, doc_url):
    """The owner's close-or-retest ask: each untested check with its exact blocker, then the report."""
    return f"{task}: {n} check(s) not tested: {why}. Report {doc_url}. Close it or retest?"


def nt_vague(checks):
    """NOT_TESTED checks whose env_fix names no exact blocker (< NT_MIN_WORDS words): finalize -Check refuses them."""
    return [ps(c.get('id')) for c in checks if isinstance(c, dict) and ps(c.get('result')).upper() == 'NOT_TESTED' and len(ps(c.get('env_fix')).split()) < NT_MIN_WORDS]


NT_HISTORY = r'(?i)\b(first attempt|earlier|previous(?:ly)?|prior|before the retry|was)\b[^.;|]{0,40}?\bNOT[_ ]TESTED\b'   # a retried attempt's history, not today's status


def pass_says_nt(checks, d=''):
    """PASS rows whose observed / verify says NOT_TESTED or that ran differently (notAsWritten): publish counts the status, so results patch and finalize -Check refuse them.
    firstAttempt is left out: adoptRetry (testy.js) stores the retried NOT_TESTED attempt there by design."""
    return [ps(c.get('id')) for c in checks if isinstance(c, dict) and ps(c.get('result')).upper().startswith('PASS')
            and (ps(c.get('notAsWritten')).strip() or re.search(r'\bNOT[_ ]TESTED\b', re.sub(NT_HISTORY, '', f"{note_full(d, c, 'observed') if d else ps(c.get('observed'))} {ps(c.get('verify'))}")))]


def kit_caused_fails(checks, d=''):
    """FAIL rows citing a console error the kit browser causes (engine_playwright.kit_caused, NG05604) untagged: results patch and finalize -Check
    refuse them; a row that tags it 'kit-caused' failed on something else. d (<run>/<code>): its target's browser block wins, as browser_opts."""
    from _kit.jsonio import read_json
    from pokey.lib import browser, engine_playwright as ep, targets
    cf, run = read_json(targets.targets_file(), {}) or {}, (read_json(osp.join(osp.dirname(d), 'run.json'), {}) if d else {}) or {}
    item = next((i for i in run.get('items') or [] if isinstance(i, dict) and i.get('code') == osp.basename(d)), {}) if isinstance(run, dict) else {}
    tn = ps(item.get('target') or (run.get('target') if isinstance(run, dict) else ''))
    bo = browser.browser_opts((cf.get('targets') or {}).get(tn), cf)
    texts = {ps(c.get('id')): f"{note_full(d, c, 'observed') if d else ps(c.get('observed'))} {ps(c.get('verify'))}"
             for c in checks if isinstance(c, dict) and ps(c.get('result')).upper() == 'FAIL'}
    return [i for i, t in texts.items() if ep.kit_caused(t, bo) and not re.search(r'(?i)\bkit-caused\b', t)]


KIT_CAUSED_FIX = 'judge the check on the rest (nothing else failed: PASS_WITH_NOTE "(c) kit-caused: NG05604"; else tag it "kit-caused" in the text)'


# ---- markdown: ConvertTo-QaReportData, Build-QaReportMd
def _files(m):
    return (m or {}).get('files') or {}


def _f(m, f):
    return _files(m).get(f) or {}


def _md_esc(t):
    return re.sub(r'\r?\n', ' ', ps(t).replace('|', r'\|')).strip()


def _peek_span(s):
    """One preview span <= 80 chars (kitbag.py code_findings refuses a longer inline span)."""
    s = re.sub(r'[`|]', "'", ps(s))
    return '`' + (s[:79] + '…' if len(s) > 80 else s) + '`'


def _peek(d, f, c, line=False):
    """Preview: an api call '<METHOD> <path> -> <status>' first, then the fields the check's notes name, then the first ones."""
    p = next((x for x in (f'{d}/shots/{f}', f'{d}/evidence/{f}') if osp.exists(x)), None)
    if not p or not re.search(r'\.(json|log|txt)$', f):
        return ''
    ln, mx = [], 2 if line else 8
    if f.endswith('.json'):
        hits, first, seen = [], [], [0]
        notes = f"{ps(c.get('observed'))} {ps(c.get('what_was_done'))}"

        def walk(v, at):
            seen[0] += 1
            if seen[0] - 1 > 3000 or (len(first) >= mx and len(hits) >= 3):
                return
            if isinstance(v, dict):
                for k in v:
                    if k.lower() not in ('meta', 'headers'):
                        walk(v[k], f"{at}{'.' if at else ''}{k}")
            elif isinstance(v, list):
                for n, x in enumerate(v[:3]):
                    walk(x, f'{at}[{n}]')
            else:
                s = re.sub(r'\s+', ' ', ps(v))
                pk = '…' + at[-47:] if len(at) > 48 else at
                one = f'{pk}: {s[:min(76 - len(pk), len(s))]}'
                if len(first) < mx:
                    first.append(one)
                if not isinstance(v, bool) and len(s) >= 3 and len(hits) < 3 and s in notes:
                    hits.append(one)
        try:
            with open(p, encoding='utf-8-sig') as h:
                jv = json.load(h)
        except (OSError, ValueError):
            jv = None
        rq, rs = (jv.get('request'), jv.get('response')) if isinstance(jv, dict) else (None, None)
        if isinstance(rq, dict) and isinstance(rs, dict):   # pokey.py api
            u = ps(rq.get('url') or rq.get('path'))
            pu = urlparse(u)
            path = (pu.path + (f'?{pu.query}' if pu.query else '')) if pu.scheme and pu.netloc else ''
            path = path or u
            ln.append(f"{ps(rq.get('method'))} {path[:60]} -> {ps(rs.get('status'))}")
            walk(rs.get('body'), 'body')
        else:
            walk(jv, '')
        ln += (hits + [x for x in first if x not in hits])[:len(hits) if line and hits else mx]
    else:
        try:
            with open(p, encoding='utf-8-sig', errors='replace') as h:
                rows = [x.rstrip('\r\n') for x in h if x.strip()]
        except OSError:
            rows = []
        ln += rows[-(1 if line else 3):]
    if line:
        return _peek_span(' · '.join(ln))
    return '<br>'.join(_peek_span(x) for x in ln)


LABEL = {'PASS': 'PASS', 'PASS_WITH_NOTE': 'PASS (note)', 'FAIL': '**FAIL**', 'NOT_TESTED': 'NOT TESTED', 'PENDING': 'PENDING', 'OUT_OF_SCOPE': 'OUT OF SCOPE'}


def _checks(res):
    """The result rows, result upper-cased (any case counts, as finalize and nt_reasons read it); copies, res untouched."""
    return [{**c, 'result': ps(c.get('result')).upper()} for c in (res.get('checks') or []) if isinstance(c, dict)]


def verdict(checks):
    """(colour, words) both reports lead with: the worst status present wins."""
    n = {k: sum(1 for c in checks if c.get('result') == k) for k in LABEL}
    return (('#991b1b', 'Failures found') if n['FAIL'] else ('#374151', 'Partly tested') if n['NOT_TESTED'] else
            ('#1e40af', 'Passed so far — other-lane checks pending') if n['PENDING'] else ('#166534', 'All checks passed'))


def report_data(title, code, item, res, map_, run, tester, date, guide_url, cells=None, d=''):
    """ConvertTo-QaReportData: the qa-report format's data; cells (a dict) gets the human doc's row per check id."""
    if (map_ or {}).get('files') is None:
        map_ = {'files': {}, 'folderLink': (map_ or {}).get('folderLink')}   # no upload map yet (-Check): plain file names
    fs = _files(map_)

    def url(f):
        return ps(_f(map_, f).get('link')).replace(' ', '%20')

    def md_img(f):
        u = _f(map_, f).get('src') or _f(map_, f).get('link')
        m = re.match(r'^[A-Za-z0-9]+-([A-Za-z]*\d+[a-z]?)_', f)
        return f"![{m.group(1) + ': ' if m else ''}{caption(f)}]({ps(u).replace(' ', '%20')} \"{img_width(f)}\")"

    def lnk(f):
        return f'[{f}]({url(f)})' if fs.get(f) else f

    def verify_md(c):
        vf = verify_file(code, c)
        if vf and fs.get(vf):
            s = verify_status(c.get('verify'))
            return f"{s + ' · ' if s else ''}full text: {lnk(vf)}"
        return _md_esc(ps(c.get('verify')).replace(' | ', ' · '))

    checks = _checks(res)
    n = {k: sum(1 for c in checks if c.get('result') == k) for k in LABEL}
    fails = [c for c in checks if c.get('result') == 'FAIL']
    subs = [s for s in (item.get('subtasks') or []) if s]
    info = [{'k': 'Scope', 'v': f"[{_md_esc(item.get('title'))}]({guide_url}) (tester guide)" if guide_url else _md_esc(item.get('title'))}]
    if subs:
        rows = []
        for st in subs:
            mr_n = len([x for m in items(st.get('mrs')) for x in ps(m).split(',') if x.strip()])
            rows.append(f"[{_md_esc(st.get('id'))}]({task_link(st.get('id'))}){f' · {mr_n} MR' + ('s' if mr_n != 1 else '') if mr_n else ''}")
        info.append({'k': 'Tasks', 'v': '<br>'.join(rows)})
    if items(run.get('envLines')):
        info.append({'k': 'Environment', 'v': '<br>'.join(_md_esc(x) for x in items(run.get('envLines')))})
    info += [{'k': 'Tested by', 'v': f'{_md_esc(tester)} with Claude Code · {date}'},
             {'k': 'Evidence', 'v': f"{_md_esc(map_.get('folderLink'))} · {len(fs)} files"}]
    tasks = []
    for st in subs or [{'id': '', 'name': item.get('title')}]:
        tc = [c for c in checks if not st.get('id') or c.get('subtask_id') == st.get('id') or len(subs) == 1]
        tn = {k: sum(1 for c in tc if c.get('result') == k) for k in LABEL}
        tk = sum(1 for c in tc if c.get('result') == 'FAIL' and ps(c.get('knownBug')).strip())   # known defects: FAIL, not the task's own
        status = ('failed' if tn['FAIL'] > tk else f"passed ({tk} known defect{'s' if tk != 1 else ''})" if tk and not tn['NOT_TESTED'] and not tn['PENDING']
                  else 'partly tested' if tn['NOT_TESTED'] else 'pending' if tn['PENDING'] else 'passed')
        tasks.append({'name': _md_esc(st.get('name')), 'pass': tn['PASS'] + tn['PASS_WITH_NOTE'], 'fail': tn['FAIL'], 'nt': tn['NOT_TESTED'], 'status': status})
    results = []
    for c in checks:
        cid = ps(c.get('id'))
        if c.get('result') == 'FAIL':
            saw = '[details](#' + re.sub(r'[^\w\- ]', '', f"{cid} — {ps(c.get('screen'))}".lower()).replace(' ', '-') + ')'
        else:
            saw = _md_esc(c.get('observed'))
        if c.get('result') == 'NOT_TESTED' and ps(c.get('env_fix')).strip():
            saw += f"<br>**Blocked:** {_md_esc(nt_blocker(c))}"
        evc = []
        for e in items(c.get('evidence')):
            e = ps(e)
            if re.search(r'\.(png|jpe?g)$', e) and fs.get(e):
                evc.append(md_img(e))
            elif pk := _peek(d, e, c):
                ext = osp.splitext(e)[1].lstrip('.').lower() or 'file'
                evc.append(f'{pk}<br>[full {ext}]({url(e)})')
            else:
                evc.append(f'file: {lnk(e)}')
        vt = [w for w in re.split(r'\s+', ps(c.get('verify')).replace(' | ', ' · ')) if w]
        rt = f" (re-test: {_md_esc(' '.join(vt[:20]))}{' …' if len(vt) > 20 else ''})" if vt else ''
        kb = ps(c.get('knownBug')).strip()
        kn = f' (known: [{_md_esc(kb)}]({task_link(kb)}))' if kb and c.get('result') == 'FAIL' else ''
        if cells is not None:   # the human doc's row (devtools.py _row_cells: by id, case or screen); one line per file
            hev = []
            for e in items(c.get('evidence')):
                e = ps(e)
                if re.search(r'\.(png|jpe?g)$', e) and fs.get(e):
                    hev.append(md_img(e))
                elif (pk := _peek(d, e, c, line=True)) and fs.get(e):
                    hev.append(f'{pk} [{caption(e)}]({url(e)})')
                else:
                    hev.append(f'file: {lnk(e)}')
            r = ps(c.get('result'))
            cells[cid] = {'result': r.replace('_', ' ') + (f' (known: {kb})' if kn else ''), 'evidence': '<br>'.join(hev), 'case': ps(c.get('case')),
                          'screen': ps(c.get('screen')),
                          'why': ' '.join(nt_blocker(c).split()[:25]) if r == 'NOT_TESTED' and ps(c.get('env_fix')).strip()
                          else ps(c.get('observed')).split(' vs ', 1)[0].strip() if r not in ('PASS', 'PASS_WITH_NOTE', 'FAIL') else ''}
        results.append({'check': f"**{_md_esc(cid)}** {_md_esc(c.get('screen'))}", 'result': f"{LABEL.get(ps(c.get('result')), '')}{kn}{rt}", 'saw': saw,
                        'ev': '<br>'.join(evc)})
    fd = []
    for c in fails:
        kb = ps(c.get('knownBug')).strip()
        fd.append({'id': ps(c.get('id')), 'screen': ps(c.get('screen')), 'steps': ps(c.get('what_was_done')), 'saw': ps(c.get('observed')), 'known': kb,
                   'knownUrl': task_link(kb) if kb else '', 'verify': verify_md(c) if c.get('verify') else ''})
    v_notes = [c for c in checks if c.get('result') != 'FAIL' and c.get('verify') and ps(c.get('verify')) != verify_status(c.get('verify'))]
    setup = items(res.get('setup_changes')) + items(res.get('data_created'))
    ev = []
    for f in sorted(fs, key=str.lower):
        m = re.match(r'^[A-Za-z0-9]+-([A-Za-z]*\d+)', f)
        ev.append({'file': lnk(f), 'check': m.group(1) if m else '', 'shows': _md_esc(caption(f))})
    return {'title': ps(title), 'code': ps(code), 'date': ps(date), 'verdict': verdict(checks)[1], 'pass': n['PASS'] + n['PASS_WITH_NOTE'], 'note': n['PASS_WITH_NOTE'],
            'fail': n['FAIL'], 'nt': n['NOT_TESTED'], 'pend': n['PENDING'], 'oos': n['OUT_OF_SCOPE'], 'total': len(checks), 'info': info, 'tasks': tasks,
            'results': results, 'fails': fd,
            'notes': note_bullets(v_notes, verify_md) + [_md_esc(x) for x in items(res.get('findings'))],
            'setup': [_md_esc(x) for x in setup], 'evidence': ev}


def report_md(title, code, item, res, map_, run, tester, date, guide_url, cells=None, d=''):
    """Build-QaReportMd: formats/qa-report.json through the document engine."""
    from _kit.markdown import format_doc
    return format_doc('qa-report', report_data(title, code, item, res, map_, run, tester, date, guide_url, cells, d))


# ---- html: Build-QaReport (lib/report.py), the report page
def esc(t):
    """WebUtility.HtmlEncode: & < > " ' and U+00A0-U+00FF as numeric entities."""
    s = _html.escape(ps(t), quote=True).replace('&#x27;', '&#39;')
    return re.sub(r'[\xa0-\xff]', lambda m: f'&#{ord(m.group(0))};', s)


def esc_code(t):
    """Escaped text with its `backtick` spans monospace on grey (a span: Docs' import drops <code> styles)."""
    return re.sub(r'`([^`]+)`', lambda m: f"<span style=\"font-family:'Roboto Mono';font-size:9pt;background-color:#f1f3f4\">{m.group(1)}</span>", esc(t))


PALETTE = {'PASS': {'fg': '#166534', 'bg': '#dcfce7', 'label': 'PASS'}, 'PASS_WITH_NOTE': {'fg': '#92400e', 'bg': '#fef3c7', 'label': 'PASS (note)'},
           'FAIL': {'fg': '#991b1b', 'bg': '#fee2e2', 'label': 'FAIL'}, 'NOT_TESTED': {'fg': '#374151', 'bg': '#f3f4f6', 'label': 'NOT TESTED'},
           'PENDING': {'fg': '#1e40af', 'bg': '#dbeafe', 'label': 'PENDING'},
           'OUT_OF_SCOPE': {'fg': '#6b7280', 'bg': '#f9fafb', 'label': 'OUT OF SCOPE'}}   # OUT_OF_SCOPE: never-tested channel
FONT = 'font-family:Arial,Helvetica,sans-serif'
CELL = 'border:1px solid #d1d5db;padding:6px 8px;vertical-align:top;font-size:10pt'
H2 = "<h2 style='font-size:13pt;border-bottom:2px solid {};padding-bottom:3px;margin-top:{}px{}'>"


def pal(r):
    """An unknown result renders plain."""
    return PALETTE.get(ps(r)) or {'fg': '#111827', 'bg': '#ffffff', 'label': ps(r) if r else '(no result)'}


def _chip(k, n):
    p = PALETTE[k]
    return (f"<td style='background:{p['bg']};color:{p['fg']};padding:8px 14px;text-align:center;{FONT};border:1px solid #ffffff'><span style='font-size:18pt;"
            f"font-weight:bold'>{n}</span><br><span style='font-size:8pt;font-weight:bold'>{p['label']}</span></td>")


def _img(map_, f, w):
    src = esc(_f(map_, f).get('src')) if _f(map_, f).get('src') else esc(_f(map_, f).get('link'))
    m = re.match(r'^[A-Za-z0-9]+-([A-Za-z]*\d+[a-z]?)_', f)   # caption = check id + what it shows
    return (f"<p style='margin:4px 0 12px 0'><img src='{src}' width='{w}'><br><span style='font-size:9pt;color:#6b7280'>"
            f"{esc((m.group(1) + ': ' if m else '') + caption(f))} · <a href='{esc(_f(map_, f).get('link'))}'>{esc(f)}</a></span></p>")


def _fact(k, v):
    return f"<tr><td style='{CELL};background:#f8fafc;width:22%'><b>{k}</b></td><td style='{CELL}'>{v}</td></tr>"


def report_html(title, code, item, res, map_, run, tester, date, guide_url, doc_note=''):
    """Build-QaReport: the styled HTML report (colour chips, zebra tables, gallery)."""
    fs = _files(map_)
    checks = _checks(res)
    n = {k: sum(1 for c in checks if c.get('result') == k) for k in PALETTE}
    fails = [c for c in checks if c.get('result') == 'FAIL']
    pass_all = n['PASS'] + n['PASS_WITH_NOTE']
    vd = verdict(checks)
    h = []
    a = h.append

    def v_full(c):
        vf = verify_file(code, c)
        if vf and fs.get(vf):
            s = verify_status(c.get('verify'))
            return f"{esc(s) + ' · ' if s else ''}full text: <a href='{esc(fs[vf].get('link'))}'>{esc(vf)}</a>"
        return esc(c.get('verify'))

    a(f"<html><head><meta charset='utf-8'></head><body style='{FONT};color:#111827;font-size:10.5pt'>")
    a(f"<p style='font-size:9pt;color:#6b7280;margin:0'>TEST RESULTS · {esc(date)}</p>")
    a(f"<h1 style='font-size:20pt;margin:2px 0 4px 0;color:#111827'>{esc(title)} — {esc(code)}</h1>")
    a(f"<p style='font-size:12pt;margin:0 0 10px 0;color:{vd[0]}'><b>{vd[1]}</b></p>")
    a("<table style='border-collapse:collapse;margin:6px 0 12px 0'><tr>")
    for k in ('PASS', 'PASS_WITH_NOTE', 'FAIL', 'NOT_TESTED', 'PENDING', 'OUT_OF_SCOPE'):
        if n[k] or k in ('PASS', 'FAIL'):
            a(_chip(k, n[k]))
    a('</tr></table>')
    glance = f"{pass_all} of {len(checks) - n['OUT_OF_SCOPE']} checks pass"
    if n['PASS_WITH_NOTE']:
        glance += f" ({n['PASS_WITH_NOTE']} with a note)"
    if fails:
        glance += (f'. {len(fails)} failed: ' + ', '.join(f"{ps(c.get('id'))} ({ps(c.get('screen'))})" for c in fails)
                   + (' — confirmed by an independent re-test' if any(verify_status(c.get('verify')) == 'confirmed' for c in fails) else ''))
    if n['NOT_TESTED']:
        glance += f". {n['NOT_TESTED']} not tested (reasons below)"
    if n['PENDING']:
        glance += f". {n['PENDING']} app/other-lane checks are tested separately"
    if n['OUT_OF_SCOPE']:
        glance += f". {n['OUT_OF_SCOPE']} out of scope (channels never tested by agent QA)"
    a(H2.format('#647c64', 14, '') + f'At a glance</h2><p>{esc(glance)}.</p>')
    if doc_note:
        a(f"<p style='background:#f3f4f6;padding:6px 8px'>{doc_note}</p>")
    a("<table style='border-collapse:collapse;width:100%;margin:8px 0'>")
    a(_fact('Scope', f"<a href='{esc(guide_url)}'>{esc(item.get('title'))}</a> (tester guide)" if guide_url else esc(item.get('title'))))
    subs = [s for s in (item.get('subtasks') or []) if s]
    if subs:
        a(_fact('Tasks', '<br>'.join(f"<a href='{esc(task_link(s.get('id')))}'>{esc(s.get('name'))}</a>"
                                     + (f" <span style='color:#6b7280'>· MRs {esc(s.get('mrs'))}</span>" if s.get('mrs') else '') for s in subs)))
    if items(run.get('envLines')):
        a(_fact('Environment', '<br>'.join(esc(x) for x in items(run.get('envLines')))))
    a(_fact('Tested by', f'{esc(tester)} with Claude Code · {esc(date)}'))
    a(_fact('Evidence', f"<a href='{esc(map_.get('folderLink'))}'>{esc(map_.get('label'))}</a> · {len(fs)} files"))
    a('</table>')
    a(H2.format('#647c64', 16, '') + 'Results</h2>')
    a("<table style='border-collapse:collapse;width:100%'><tr>")
    for name, w in (('Check', '14%'), ('Result', '12%'), ('Observed', '34%'), ('Evidence', '40%')):   # th: Docs repeats the header row
        a(f"<th style='{CELL};background:#324332;color:#ffffff;text-align:left;width:{w}'><b>{name}</b></th>")
    a('</tr>')
    for i, c in enumerate(checks):   # evidence inline in its row: images, then one line per data file
        p, zebra = pal(c.get('result')), '#f8fafc' if i % 2 else '#ffffff'
        vs = verify_status(c.get('verify'))
        v = f"<br><span style='font-size:8pt;color:#374151'>re-test: {esc(vs)}</span>" if vs else ''
        kb = ps(c.get('knownBug')).strip()
        if kb and c.get('result') == 'FAIL':
            v = f" (known: <a href='{esc(task_link(kb))}'>{esc(kb)}</a>){v}"
        ev = ''.join(_img(map_, e, min(260, img_width(e))) if re.search(r'\.(png|jpe?g)$', e) else f"file: <a href='{esc(fs[e].get('link'))}'>{esc(e)}</a><br>"
                     for e in map(ps, items(c.get('evidence'))) if fs.get(e))
        a(f"<tr style='background:{zebra}'><td style='{CELL}'><b>{esc(c.get('id'))}</b> {esc(c.get('screen'))}</td><td style='{CELL};background:{p['bg']};"
          f"color:{p['fg']}'><b>{p['label']}</b>{v}</td><td style='{CELL}'>{esc_code(c.get('observed'))}</td><td style='{CELL}'>{ev}</td></tr>")
    a('</table>')
    if fails:
        a(H2.format('#991b1b', 16, ';color:#991b1b') + 'Failures in detail</h2>')
        for c in fails:
            a(f"<h3 style='font-size:11.5pt;margin:12px 0 4px 0'>{esc(c.get('id'))} — {esc(c.get('screen'))}</h3><table style='border-collapse:collapse;width:100%'>")
            a(_fact('Steps', esc_code(c.get('what_was_done'))))
            a(_fact('What we saw', esc_code(c.get('observed'))))
            if c.get('verify'):
                a(_fact('Independent re-test', v_full(c)))
            if kb := ps(c.get('knownBug')).strip():
                a(_fact('Known defect', f"tracked in <a href='{esc(task_link(kb))}'>{esc(kb)}</a>; no new bug task"))
            a('</table>')
    notes = [c for c in checks if c.get('result') in ('PASS_WITH_NOTE', 'NOT_TESTED', 'OUT_OF_SCOPE')]
    finds = res.get('findings') or []
    finds = finds if isinstance(finds, list) else [finds]
    if notes or finds:
        a(H2.format('#1f3a68', 16, '') + 'Notes</h2><ul>')
        for c in notes:
            extra = f'<br>re-test / note audit: {v_full(c)}' if c.get('verify') and ps(c.get('verify')) != verify_status(c.get('verify')) else ''
            if c.get('result') == 'NOT_TESTED' and ps(c.get('env_fix')).strip():
                extra = f'<br><b>Blocked:</b> {esc(nt_blocker(c))}{extra}'
            a(f"<li><b>{esc(c.get('id'))}</b> ({pal(c.get('result'))['label']}): {esc(c.get('observed'))}{extra}</li>")
        for f in finds:
            a(f'<li>{esc(f)}</li>')
        a('</ul>')
    setup = items(res.get('setup_changes')) + items(res.get('data_created'))
    if setup:
        a(H2.format('#1f3a68', 16, '') + 'Setup changes and test data</h2><ul>' + ''.join(f'<li>{esc(x)}</li>' for x in setup) + '</ul>')
    if fs:
        a(H2.format('#1f3a68', 16, '') + "Evidence index</h2><table style='border-collapse:collapse;width:100%'><tr>")
        for name in ('File', 'Check', 'Type', 'Shows'):
            a(f"<th style='{CELL};background:#1f3a68;color:#ffffff;text-align:left'><b>{name}</b></th>")
        a('</tr>')
        for f in sorted(fs, key=str.lower):
            m = re.match(r'^[A-Za-z0-9]+-([A-Za-z]*\d+)', f)
            kind = next((t for rx, t in ((r'\.(png|jpe?g)$', 'Screenshot'), (r'\.json$', 'API / data'), (r'\.(jsonl|ndjson)$', 'Data (JSON lines)'),
                                          (r'\.(log|txt)$', 'Log'), (r'\.csv$', 'Export (CSV)'), (r'\.pdf$', 'Document (PDF)'), (r'\.mp4$', 'Recording'))
                         if re.search(rx, f, re.I)), 'File')
            a(f"<tr><td style='{CELL}'><a href='{esc(fs[f].get('link'))}'>{esc(f)}</a></td><td style='{CELL}'>{esc(m.group(1) if m else '')}</td>"
              f"<td style='{CELL}'>{kind}</td><td style='{CELL}'>{esc(caption(f))}</td></tr>")
        a('</table>')
    a('</body></html>')
    return ''.join(h)
