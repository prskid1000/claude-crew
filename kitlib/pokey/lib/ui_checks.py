"""ui_checks.py: layout faults, contrast, hit tests for any web UI, selector-free, and the qa.matrix loop (port of
lib/ui_checks.py); browser.py re-exports them. Usage: from pokey.lib import browser as b; b.layout_issues(s.page);
b.contrast(s.page, '.icon'); a case at every variant: python -X utf8 <kit>/kitlib/pokey/lib/matrix.py; kitbag.py ui-check's render: (cwd <kit>/kitlib) python -X utf8 -m pokey.lib.ui_checks
page-check < <json>. Exit codes: none (a module) · page-check: 0 one JSON line · 1 the render failed · 2 usage.
Sections: L11-92 checks · L95-298 matrix · L301-391 waits · L394-471 page check"""
import base64, hashlib, html, os, os.path as osp, re, threading, time

from pokey.lib import engine_playwright as ep


# ---- checks: layout, contrast, hit test
LAYOUT_JS = r"""([scope, ignore]) => {
  const W = innerWidth, H = innerHeight, skip = (e) => ignore.some((x) => e.closest(x)), R = document.createRange()
  const lab = (e) => `${e.tagName.toLowerCase()}${e.id ? '#' + e.id : ''}${typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : ''} "${(e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 30)}"`
  const shown = (e) => { const c = getComputedStyle(e), r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && c.visibility !== 'hidden' && +c.opacity > 0 && !skip(e) }
  const view = (e, b) => {
    let [l, t, r, d] = [Math.max(b.left, 0), Math.max(b.top, 0), Math.min(b.right, W), Math.min(b.bottom, H)], cut = false
    for (let p = e; p && p !== document.documentElement; p = p.parentElement) {
      const c = getComputedStyle(p); if (c.overflowX === 'visible' && c.overflowY === 'visible') continue
      const q = p.getBoundingClientRect()
      if (/hidden|clip/.test(c.overflowX + c.overflowY) && (b.right > q.right + 1 || b.bottom > q.bottom + 1 || b.left < q.left - 1 || b.top < q.top - 1)) cut = true
      l = Math.max(l, q.left); t = Math.max(t, q.top); r = Math.min(r, q.right); d = Math.min(d, q.bottom)
    }
    return r - l > 1 && d - t > 1 ? { box: { left: l, top: t, right: r, bottom: d }, cut } : null
  }
  const textBox = (e) => { const ns = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim()); if (!ns.length) return null
    const bs = ns.map((n) => { R.selectNodeContents(n); return R.getBoundingClientRect() })
    return { left: Math.min(...bs.map((b) => b.left)), top: Math.min(...bs.map((b) => b.top)), right: Math.max(...bs.map((b) => b.right)), bottom: Math.max(...bs.map((b) => b.bottom)) } }
  const els = [...(document.querySelector(scope) || document.body).querySelectorAll('*')].filter(shown), covered = [], overlaps = [], clipped = []
  for (const e of els.filter((x) => x.matches('a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[role=tab]'))) {
    const v = view(e, e.getClientRects()[0] || e.getBoundingClientRect()); if (!v) continue
    const hit = document.elementFromPoint((v.box.left + v.box.right) / 2, (v.box.top + v.box.bottom) / 2)
    if (hit && !e.contains(hit) && !hit.contains(e) && !skip(hit)) covered.push({ el: lab(e), by: lab(hit) })
  }
  const texts = els.map((e) => { const b = textBox(e), v = b && view(e, b); return v && [e, v.box, v.cut] }).filter(Boolean).slice(0, 1500)
  texts.forEach(([e, , cut]) => cut && clipped.push(lab(e)))
  for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
    const [a, p] = texts[i], [b, q] = texts[j]
    if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 2 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 2 && !a.contains(b) && !b.contains(a)) overlaps.push({ a: lab(a), b: lab(b) })
  }
  return { count: covered.length + overlaps.length + clipped.length, covered: covered.slice(0, 30), overlaps: overlaps.slice(0, 30), clipped: clipped.slice(0, 30) }
}"""


def layout_issues(page, scope='body', ignore=()):
    """Controls another element covers, text boxes overlapping, text cut by an overflow hidden / clip box; ignore: selectors skipped
    -> {count, covered, overlaps, clipped} (each <= 30)."""
    return page.evaluate(LAYOUT_JS, [scope, list(ignore)])


CONTRAST_JS = r"""(e) => {
  const px = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  const rgba = (s) => { const n = (String(s).match(/[\d.]+/g) || []).map(Number); if (/^rgba?\(/.test(s) && n.length >= 3) return [n[0], n[1], n[2], n[3] ?? 1]
    if (!CSS.supports('color', s)) return null   // none, url(#gradient)
    px.clearRect(0, 0, 1, 1); px.fillStyle = s; px.fillRect(0, 0, 1, 1); const d = px.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255] }
  const over = (f, b) => f.slice(0, 3).map((x, i) => x * f[3] + b[i] * (1 - f[3]))
  const text = [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())
  const g = text ? e : [e, ...e.querySelectorAll('path,circle,rect,polygon,ellipse,line,use')].find((x) => x instanceof SVGElement) || e, gc = getComputedStyle(g)
  const fg = (!text && g instanceof SVGElement && [gc.fill, gc.stroke].map(rgba).find((x) => x && x[3] > 0)) || rgba(getComputedStyle(e).color)
  const layers = []; let approx = false
  if (!fg) return { ratio: null, text, approx: true, note: 'unsupported colour: ' + getComputedStyle(e).color }
  for (let p = e; p; p = p.parentElement) { const c = getComputedStyle(p), b = rgba(c.backgroundColor); if (c.backgroundImage !== 'none' || +c.opacity < 1) approx = true
    if (b && b[3] > 0) { layers.push(b); if (b[3] >= 1) break } }
  const bg = layers.reverse().reduce((acc, l) => over(l, acc), [255, 255, 255]), f = over(fg, bg)
  const lum = (c) => c.map((v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0)
  const [hi, lo] = [lum(f), lum(bg)].sort((x, y) => y - x)
  return { ratio: Math.round(((hi + 0.05) / (lo + 0.05)) * 100) / 100, text, fg: f.map(Math.round), bg: bg.map(Math.round), approx }
}"""


def contrast(page, selector, min=None):
    """WCAG contrast of the element's text (no text: its SVG fill / stroke, else colour) on the backgrounds behind it; min 4.5 text,
    3 non-text; approx: an image, gradient or opacity behind it -> {ratio, min, pass, fg, bg, approx, note?}."""
    r = page.eval_on_selector(selector, CONTRAST_JS)
    m = min if min is not None else (4.5 if r.get('text') else 3)
    return {**r, 'min': m, 'pass': r.get('ratio') is not None and r['ratio'] >= m}


HIT_JS = r"""(ts) => ts.map((t) => {
  const own = (x) => [...x.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim() === t.text)
  const all = typeof t === 'string' ? [] : [...document.querySelectorAll('body *')].filter(own), e = typeof t === 'string' ? document.querySelector(t) : all.find((x) => x.getClientRects().length) || all[0]
  if (!e) return { target: t, ok: false, by: 'not found' }
  e.scrollIntoView({ block: 'center', inline: 'center' }); const r = e.getBoundingClientRect(), h = r.width > 0 && r.height > 0 ? document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) : null
  const ok = !!h && (h === e || e.contains(h) || h.contains(e))
  return { target: t, ok, by: ok ? '' : h ? `${h.tagName.toLowerCase()}${h.id ? '#' + h.id : ''}` : 'off screen' }
})"""


def hit_test(page, targets):
    """Each control (selector | {text}) is shown and on top at its centre, as a tester clicks it -> {pass, rows: [{target, ok, by}]}."""
    rows = page.evaluate(HIT_JS, targets if isinstance(targets, list) else [targets])
    return {'pass': bool(rows) and all(x['ok'] for x in rows), 'rows': rows}


# ---- matrix: qa.matrix variants, serial on s.page or a browser context each (parallel threads), the case CLI (matrix.py)
def dims(v):
    """Parse '<width>x<height>' viewport string into Playwright viewport dict, raising ValueError if invalid."""
    try:
        w, h = (int(x) for x in str(v).split('x'))
    except ValueError:
        w = h = 0
    if not (w > 0 and h > 0):
        raise ValueError(f'qa.matrix.viewports "{v}" is not <width>x<height>, e.g. 1280x720: fix kit.local.json')
    return {'width': w, 'height': h}


def variants(m):
    """The axes' product; an empty axis = off."""
    def ax(k):
        return m.get(k) or [None]
    out = []
    for viewport in ax('viewports'):
        for font_scale in ax('fontScales'):
            for theme in ax('themes'):
                for locale in ax('locales'):
                    if viewport:
                        dims(viewport)
                    parts = [viewport, font_scale is not None and f'f{font_scale}', theme, locale]
                    out.append({'viewport': viewport, 'fontScale': font_scale, 'theme': theme, 'locale': locale,
                                'tag': '_'.join(re.sub(r'[^a-z0-9.]+', '-', str(x).lower()) for x in parts if x)})
    return out


def _scheme(v):
    return v['theme'].lower() if re.fullmatch(r'(?i)light|dark', v.get('theme') or '') else None


def _variant_page(s, browser, v, state, hold):
    """A context of browser: own viewport, locale, colour scheme, s.page's login (storage state), its tab registered (browser.py)."""
    from pokey.lib import browser as b
    vp = v.get('viewport') and dims(v['viewport'])
    kw = {'viewport': vp, 'locale': v.get('locale'), 'color_scheme': _scheme(v), 'user_agent': ep.marked_ua(browser), 'storage_state': state}
    ctx = browser.new_context(**{k: x for k, x in kw.items() if x})
    hold['close'] = lambda: ctx.close()
    ep.block_service_workers(ctx, b.browser_opts(getattr(s, 'target', None)))   # as the session's own context (browser.session)
    page = b.open_tab(browser, s.key, agent=b.qa_of(s.page).get('agent'), ctx=ctx)
    hold['close'] = lambda: (b.close_tab(page, s.key), ctx.close())
    b.set_qa(page, b.qa_of(s.page))
    if re.match(r'^https?:', hold['url']):
        _load(b, page, hold['url'])
    if v.get('fontScale'):
        _font_scale(b, page, v['fontScale'])
    return page


def _load(b, page, url):
    """url on page; raises on a load error, an error status or the login page. A page that is never quiet did load."""
    try:
        r = page.goto(url, wait_until='networkidle', timeout=90000)   # param-ok: hang bound
    except Exception as e:
        if 'Timeout' not in str(e):
            raise
        r = None
    if r and r.status >= 400:
        raise RuntimeError(f'{url} did not load: status {r.status}')
    t = (b.qa_of(page) or {}).get('t')
    if t and t.get('webLogin') and url.startswith(t['web']) and b.login_path(t) not in url and b.on_login(page, t):
        raise RuntimeError(f'{url} shows the login page: {page.url}')


def _font_scale(b, page, scale):
    """The browser's default font size x scale (1 = back to normal)."""
    cdp = b._cdp(page)
    if not cdp:
        raise RuntimeError(f'fontScale {scale}: needs a Chromium engine (chrome | chromium)')
    cdp.send('Page.setFontSizes', {'fontSizes': {'standard': round(16 * float(scale)), 'fixed': round(13 * float(scale))}})


def matrix(s, fn, m, parallel=1, variant_sec=300):
    """fn per variant (m = qa.matrix); parallel <= 1 without locale / theme: on s.page in turn, its viewport restored after; else each
    variant in its own context (fn gets v['page']: never s.page), n at once on worker threads, each its own Playwright connection
    to the session's browser; a throw is that variant's FAIL; a variant past variant_sec is a FAIL (its thread is abandoned)."""
    vs, out = variants(m), []
    own = any(x.get('locale') or _scheme(x) for x in vs)
    if parallel <= 1 and not own:
        v0, scaled = s.page.viewport_size, False
        try:
            for v in vs:
                if v.get('viewport'):
                    s.page.set_viewport_size(dims(v['viewport']))
                t0 = time.time()
                try:
                    if v.get('fontScale') or scaled:
                        from pokey.lib import browser as b
                        scaled = True
                        _font_scale(b, s.page, v.get('fontScale') or 1)
                    res = fn({**v, 'page': s.page})
                except Exception as e:   # one variant's throw is its FAIL row, the rest still run
                    res = {'result': 'FAIL', 'error': str(e)[:300]}
                out.append({'variant': v['tag'], 'result': res, 'ms': int((time.time() - t0) * 1000)})
        finally:
            if v0:
                s.page.set_viewport_size(v0)
            if scaled:
                try:
                    _font_scale(b, s.page, 1)
                except Exception:
                    pass
        return out
    state, url = s.page.context.storage_state(), s.page.url
    out = [None] * len(vs)
    nxt, lock = [0], threading.Lock()

    def run_one(browser, i):
        v, hold, t0 = vs[i], {'url': url}, time.time()
        try:
            out[i] = {'variant': v['tag'], 'result': fn({**v, 'page': _variant_page(s, browser, v, state, hold)})}
        except Exception as e:
            out[i] = {'variant': v['tag'], 'result': {'result': 'FAIL', 'error': str(e)[:300]}}
        finally:
            for _ in range(2):   # one retry: a busy CDP drops a close
                try:
                    hold.get('close', lambda: None)()
                    break
                except Exception:
                    time.sleep(1)
        out[i]['ms'] = int((time.time() - t0) * 1000)

    def work(main):
        try:
            browser = s.browser if main else s.connect()
        except Exception as e:
            lost.append(str(e)[:300])
            return
        while True:
            with lock:
                i = nxt[0]
                nxt[0] += 1
            if i >= len(vs):
                return
            run_one(browser, i)
    n, lost = max(1, min(parallel, len(vs))), []
    if n == 1:
        work(True)
        return out
    ts = [threading.Thread(target=work, args=(False,), daemon=True) for _ in range(n)]
    for t in ts:
        t.start()
    end = time.time() + variant_sec * len(vs)   # each variant's cap summed: a hung one does not hold the run past it
    for t in ts:
        t.join(max(0, end - time.time()))
    for i, v in enumerate(vs):
        if out[i] is None:
            out[i] = {'variant': v['tag'], 'result': {'result': 'FAIL', 'error': f'no browser connection: {lost[0]}' if len(lost) == n else f'variant timed out after {variant_sec} s (qa.matrixRun.variantSec)'}, 'ms': variant_sec * 1000}
    return out


def qa_cfg():
    """kit config qa (the org layer under kit.local.json)."""
    from pokey.lib import browser as b
    return b.kit_config().get('qa') or {}


def tester_screen(s, fn, mobile=False):
    """fn at qa.testerViewport (unset: kit.example.json's); fn's throw is raised, as a direct call would."""
    from _kit.config import cfg_at, example
    v = {**(cfg_at(example(), 'qa.testerViewport') or {}), **(qa_cfg().get('testerViewport') or {})}
    thrown = []

    def run(x):
        try:
            return fn(x)
        except Exception as e:   # matrix makes it a FAIL row; a direct-call script needs the throw itself
            thrown.append(e)
            raise
    rows = matrix(s, run, {'viewports': [v['mobile' if mobile else 'web']]})
    if thrown:
        raise thrown[0]
    return rows


def passed(r):
    return r is True or bool(re.match(r'(?i)^pass', str(r.get('result', r) if isinstance(r, dict) else r)))


def matrix_line(rows, sc=None):
    """The AI doc's "Matrix:" line (devtools.py case_gaps reads it); a reduced set names its reason."""
    tail = f" (reduced: {sc.get('reason')})" if sc and sc.get('scope') == 'reduced' else ''
    return f"Matrix: {', '.join(x.get('variant') or 'default' for x in rows)}{tail}"


NAV_TOGGLE = ('[aria-label*="menu" i][aria-expanded="false"], [aria-controls][aria-expanded="false"], .navbar-toggler, .hamburger, '
              '.menu-toggle, [class*="burger" i]')


def open_nav(page, toggle=NAV_TOGGLE):
    """A narrow screen's collapsed nav (hamburger) opened before its items are checked -> True when one was clicked."""
    for el in page.query_selector_all(toggle):
        try:
            b = el.bounding_box()
        except Exception:
            b = None
        if not b:
            continue
        page.mouse.click(b['x'] + b['width'] / 2, b['y'] + b['height'] / 2)
        time.sleep(0.6)
        return True
    return False


# ---- waits: DOM quiet, a condition, many shots as one image (browser.py settle / wait_for / sheet; never a fixed sleep)
QUIET_JS = """({ idle, max }) => new Promise((done) => { let t; const t1 = Date.now()
  const busy = () => (document.getAnimations ? document.getAnimations() : []).some((a) => a.playState === 'running')
  const end = (force) => { if (force !== true && busy() && Date.now() - t1 < max) { t = setTimeout(end, idle); return }; o.disconnect(); clearTimeout(t); done(true) }
  const o = new MutationObserver(() => { clearTimeout(t); t = setTimeout(end, idle) })
  o.observe(document, { subtree: true, childList: true, attributes: true, characterData: true }); t = setTimeout(end, idle); setTimeout(() => end(true), max) })"""


def quiet(page, max_ms, idle=250):
    """Back once the DOM is unchanged for 250 ms and no animation runs, at most max_ms; no page context: max_ms."""
    if not (max_ms and max_ms > 0):
        return
    t0 = time.time()
    try:
        ok = page.evaluate(QUIET_JS, {'idle': min(idle, max_ms), 'max': max_ms})
    except Exception:
        ok = False
    if not ok:   # a navigation mid-wait: the old wait
        page.wait_for_timeout(max(0, max_ms - (time.time() - t0) * 1000))


PROBE_JS = """({ text, gone, selector, url }) => { const b = document.body ? document.body.innerText : '', el = selector ? document.querySelector(selector) : null
  return (!text || b.includes(text)) && (!gone || !b.includes(gone)) && (!selector || !!(el && el.getClientRects().length)) && (!url || new RegExp(url).test(location.href)) }"""


def wait_for(page, w, timeout=20000, every=150):
    """'text' | {text, gone, selector (visible), url (regex), fn (page function source)} -> its ms, or a throw naming it."""
    q = {'text': w} if isinstance(w, str) else dict(w)
    url = q.get('url').pattern if hasattr(q.get('url'), 'pattern') else str(q.get('url') or '')
    t0 = time.time()
    while True:
        try:
            ok = page.evaluate(PROBE_JS, {'text': q.get('text') or '', 'gone': q.get('gone') or '', 'selector': q.get('selector') or '', 'url': url})
            ok = ok and (not q.get('fn') or page.evaluate(q['fn']))
        except Exception:
            ok = False
        if ok:
            return int((time.time() - t0) * 1000)
        if (time.time() - t0) * 1000 > timeout:
            import json
            raise TimeoutError(f"waitFor {json.dumps({**q, 'url': url or None, 'fn': 'fn' if q.get('fn') else None})}: not within {timeout} ms")
        page.wait_for_timeout(every)


def sheet(s, files, out, cols=2, width=1600):
    """Up to ~6 shots as one labelled image in a short-lived tab: one Read instead of n (each shot stays evidence)."""
    def cell(f):
        with open(f, 'rb') as h:
            b64 = base64.b64encode(h.read()).decode()
        kind = 'png' if f.lower().endswith('.png') else 'jpeg'
        return f'<figure style="margin:0"><figcaption>{html.escape(osp.basename(f))}</figcaption><img style="width:100%" src="data:image/{kind};base64,{b64}"></figure>'
    from pokey.lib import browser as b
    ctx = s.page.context   # beside another agent's tab it would stop that tab's drawing
    p = b.own_window_page(ctx.browser, ctx) if b.meta(s.page).get('own') else ctx.new_page()
    try:
        p.set_viewport_size({'width': width, 'height': 800})
        p.set_content(f'<body style="margin:0;font:16px sans-serif"><div style="display:grid;grid-template-columns:repeat({cols},1fr);gap:8px;padding:8px">'
                      f'{"".join(cell(f) for f in files)}</div></body>', wait_until='load')
        os.makedirs(osp.dirname(osp.abspath(out)), exist_ok=True)
        png = out.lower().endswith('.png')
        p.screenshot(path=out, full_page=True, type='png' if png else 'jpeg', **({} if png else {'quality': 80}))
    finally:
        try:
            p.close()
        except Exception:
            pass
    return out


def view_copy(page, file, scale):
    """The copy agents read (guard_client.py image_rule points a Read of the shot there): the viewport at scale (browser.viewScale),
    ~40% fewer image tokens; Chromium engines only (CDP clip scale), else no copy and the guard lets the shot through."""
    if not (scale and 0 < scale < 1):
        return
    try:
        from pokey.lib import browser as b
        v = page.viewport_size or {}
        x, y = page.evaluate('() => [scrollX, scrollY]')
        h = hashlib.sha1(osp.abspath(file).lower().encode('utf-8')).hexdigest()[:10]   # the guard's key: one view per shot path
        out = osp.join(b.kit_path('cache', create=True), 'shot-view', f"{h}-{re.sub(r'[.]\w+$', '.jpg', osp.basename(file))}")
        os.makedirs(osp.dirname(out), exist_ok=True)
        cdp = page.context.new_cdp_session(page)
        try:
            r = cdp.send('Page.captureScreenshot', {'format': 'jpeg', 'quality': 75, 'clip': {'x': x, 'y': y, 'width': v.get('width') or b.DEFAULTS['width'],
                                                                                            'height': v.get('height') or b.DEFAULTS['height'], 'scale': scale}})
        finally:
            cdp.detach()
        with open(out, 'wb') as fh:
            fh.write(base64.b64decode(r['data']))
    except Exception:
        pass


# ---- page check: kitbag.py ui-check's headless render (its in-page checks: ui-checks.js, set as window.__uic)
OPEN_JS = """async (id) => { if (typeof window.uiOpen === 'function') return (await window.uiOpen(id)) || ''
  const e = document.getElementById(id); if (!e) return 'no element #' + id; if ('open' in e) e.open = true; return '' }"""


def page_check(fns, href, widths, states, out, stem, opens=()):
    """Per width x theme x state: shots as loaded and with every <details> open, plus the window.__uic findings -> [{width, theme,
    state, shot, height, clipped}]. One tab, storage cleared before each load; a phone width (< 600) gets a touch context and taps.
    opens: ids opened after each load, before the clicks: the page's window.uiOpen(id) (a promise of '' or the error; the dashboard
    loads a section's lazy groups), else the <details id> itself."""
    import shutil, tempfile
    from _kit import paths
    from pokey.lib import browser as b
    if not b.CHROME:
        raise RuntimeError('no Chrome or Edge found (set CHROME_PATH)')
    ud = ep.quiet_profile(tempfile.mkdtemp(prefix='ui-check-', dir=paths.kit_path('tmp', create=True)))   # seeded prefs: no model downloads; arch-ok: under <runtime>/tmp
    ctx, touch_on, res = None, None, []
    try:
        for width in widths:
            touch = width < 600
            if touch != touch_on:   # has_touch is a context option: one relaunch when the widths cross 600 px
                if ctx:
                    ctx.close()
                ctx = ep.playwright().chromium.launch_persistent_context(ud, executable_path=b.CHROME, headless=True, has_touch=touch,
                                                                         args=[*b.QUIET_ARGS, '--disk-cache-size=1'])
                ctx.add_init_script(fns)
                ctx.add_init_script("if (top === window && window.name !== 'uic') { try { localStorage.clear(); sessionStorage.clear() } catch (e) { } window.name = 'uic' }")
                page, touch_on = (ctx.pages[0] if ctx.pages else ctx.new_page()), touch
            for theme in ('light', 'dark'):
                for si, clicks in enumerate(states):
                    clipped = []
                    page.set_viewport_size({'width': width, 'height': 844 if touch else 900})
                    page.emulate_media(color_scheme=theme)
                    page.evaluate("() => { window.name = '' }")   # fresh storage: a first visit (the init script above)
                    page.goto(href, wait_until='load')
                    for oid in opens:
                        try:
                            why = page.evaluate(OPEN_JS, oid)
                        except Exception as e:
                            why = str(e).splitlines()[0]
                        if why:
                            clipped.append({'el': f'#{oid}', 'why': f'open failed: {why}', 'text': ''})
                    for sel in clicks:
                        try:
                            (page.tap if touch else page.click)(sel, timeout=5000)   # param-ok: hang bound
                        except Exception as e:
                            clipped.append({'el': sel, 'why': f"{'tap' if touch else 'click'} failed: {str(e).splitlines()[0]}", 'text': ''})

                    def rest(when):
                        if page.evaluate('() => window.__uic.settle()'):
                            clipped.append({'el': 'page', 'why': f'never settled {when}: an animation or window.uiBusy() still running after 600 frames', 'text': ''})
                    rest('as loaded or clicked')
                    base = f"{out}/{stem}-{width}-{theme}{'-s' + str(si) if si else ''}"
                    height = page.evaluate('() => document.documentElement.scrollHeight')
                    page.screenshot(path=f'{base}.png', full_page=True)   # as the owner sees it: the page's own open / closed defaults
                    hs = page.evaluate('() => document.documentElement.scrollWidth - innerWidth')
                    if hs > 1:
                        clipped.append({'el': 'page', 'why': f'horizontal page scroll {hs} px (a wide table scrolls in its own box)', 'text': ''})
                    for fn in ('layout', 'rows', 'svgs', 'cols', 'stray') + (() if si else ('links',)):
                        clipped += page.evaluate(f'() => window.__uic.{fn}()')
                    page.evaluate('() => window.__uic.openAll()')
                    rest('with every details open')
                    clipped += page.evaluate("() => [...window.__uic.scan(), ...window.__uic.fit(), ...(typeof window.uiChecks === 'function' ? window.uiChecks() : [])]")
                    page.screenshot(path=f'{base}-open.png', full_page=True)   # every <details> open: what the clip scan read
                    res.append({'width': width, 'theme': theme, 'state': ' > '.join(clicks) or 'loaded', 'shot': f'{base}.png', 'height': height, 'clipped': clipped})
    finally:
        if ctx:
            ctx.close()
        shutil.rmtree(ud, ignore_errors=True)
    return res


if __name__ == '__main__':   # page-check: stdin {fns, href, widths, states, out, stem[, opens]} -> one JSON line (kitbag.py ui-check)
    import json, sys
    if sys.argv[1:] != ['page-check']:
        print('usage: (cwd <kit>/kitlib) python -X utf8 -m pokey.lib.ui_checks page-check < {"fns", "href", "widths", "states", "out", "stem"[, "opens"]}', file=sys.stderr)
        sys.exit(2)
    print(json.dumps(page_check(**json.load(sys.stdin))))
