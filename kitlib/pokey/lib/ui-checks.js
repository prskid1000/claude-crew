// the in-page checks, set as window.__uic on every load; pokey/lib/ui_checks.py page_check drives them (Playwright) per width x theme x
// state (selectors clicked in order, fresh storage): a full-page shot and height as loaded, then every <details> open: a second shot
// (-open) + the text that is clipped (ellipsis, line-clamp, clip-path, hidden overflow; wider than its box outside a scroll box) or squeezed
// Sections: L9-14 openAll · L15-20 settle · L21-38 scan · L39-52 layout · L53-60 fit · L61-66 cols · L67-80 stray · L81-98 rows ·
//   L99-113 svgs · L114-120 links
(() => {
// every <details> open; resolves once each one's own toggle event ran (a page re-lays out on toggle: its capture and earlier listeners
// run first); one the page closed again or removed is not waited for
const openAll = () => new Promise((done) => { const wait = new Set([...document.querySelectorAll('details')].filter((d) => !d.open)); if (!wait.size) return done()
  const chk = () => { for (const d of wait) if (!d.open || !d.isConnected) wait.delete(d); if (!wait.size) done() }
  for (const d of wait) d.addEventListener('toggle', () => { wait.delete(d); chk() }, { once: true })
  wait.forEach((d) => { d.open = true }); setTimeout(chk, 0) })
// the page at rest, never a fixed sleep (a loaded machine runs late): fonts in, finite time-based animations / transitions done, the
// page's own window.uiBusy() false (its pending timers), then 2 frames (250 ms each without rAF); 300 rounds max, then it fails loudly
const settle = async () => { const frame = () => new Promise((r) => { let n = 0; const f = () => n++ || r(); requestAnimationFrame(() => setTimeout(f, 0)); setTimeout(f, 250) })
  await document.fonts.ready
  for (let i = 0; i < 300; i++) { await frame(); await frame()
    const run = document.getAnimations().filter((a) => a.playState === 'running' && a.timeline instanceof DocumentTimeline && a.effect && a.effect.getComputedTiming().endTime !== Infinity)
    if (!run.length && !(typeof window.uiBusy === 'function' && window.uiBusy())) return 0 }
  return 1 }
const scan = () => {
  const res = [], name = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).join('.') : '')
  for (const e of document.querySelectorAll('body, body *')) {
    if (e.closest('svg,script,style,noscript,#tip') || !e.getClientRects().length) continue
    const cs = getComputedStyle(e), txt = (e.innerText || '').trim().replace(/\s+/g, ' '), fs = parseFloat(cs.fontSize), lh = parseFloat(cs.lineHeight) || fs * 1.2
    if (!txt) continue
    // owner 2026-11-19: a one-line ellipsis passes when it fits, or when a title on it or its tile holds the full text
    const tip = ((e.closest('[title]') || {}).title || '').replace(/\s+/g, ' ')
    const why = cs.textOverflow === 'ellipsis' ? (e.scrollWidth <= e.clientWidth + 1 || tip.includes(txt) ? '' : 'text-overflow: ellipsis without a title holding the full text') : cs.webkitLineClamp && cs.webkitLineClamp !== 'none' ? `line-clamp ${cs.webkitLineClamp}`
      : cs.clipPath !== 'none' ? `clip-path ${cs.clipPath}` : /hidden|clip/.test(cs.overflowY) && e.scrollHeight > e.clientHeight + 1 ? `scrollHeight ${e.scrollHeight} > clientHeight ${e.clientHeight}`
      : /auto|scroll/.test(cs.overflowX) || cs.display === 'inline' ? '' : e.scrollWidth > e.clientWidth + 1 ? `scrollWidth ${e.scrollWidth} > clientWidth ${e.clientWidth}`
      : e.clientWidth > 0 && e.clientWidth < 4 * fs && txt.length > 6 && e.clientHeight > 3 * lh ? `squeezed: ${e.clientWidth} px wide, ${Math.round(e.clientHeight / lh)} lines` : ''
    if (why) res.push({ el: name(e), why, text: txt.slice(0, 80) })
  }
  return res
}
// a canvas page exposes window.uiBoxes() = {view: [x0, y0, x1, y1], boxes: [{id, key?, own?, b: [x, y, w, h]}]} (page px): each box inside
// view, no two boxes meet (a label never against its own node: own === key); 12 listed per kind, then a count
const layout = () => {
  if (typeof window.uiBoxes !== 'function') return []
  const { view: [a, b, c, d], boxes } = window.uiBoxes(), tol = 0.5, hits = { 'off-screen': [], overlap: [] }
  for (const x of boxes) { const [l, t, w, h] = x.b; if (l < a - tol || t < b - tol || l + w > c + tol || t + h > d + tol) hits['off-screen'].push(x.id) }
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const p = boxes[i], q = boxes[j]
    if ((p.own && p.own === q.key) || (q.own && q.own === p.key)) continue
    const [pl, pt, pw, ph] = p.b, [ql, qt, qw, qh] = q.b
    if (pl + tol < ql + qw && ql + tol < pl + pw && pt + tol < qt + qh && qt + tol < pt + ph) hits.overlap.push(`${p.id} x ${q.id}`)
  }
  return Object.entries(hits).flatMap(([why, l]) => l.slice(0, 12).map((t) => ({ el: 'layout', why, text: t.slice(0, 120) }))
    .concat(l.length > 12 ? [{ el: 'layout', why, text: `and ${l.length - 12} more` }] : []))
}
// a box marked data-fit (a card) sized to its content: 24+ px blank between its content's bottom and its own padding is a gap
const fit = () => [...document.querySelectorAll('[data-fit]')].flatMap((e) => {
  if (!e.getClientRects().length) return []
  const cs = getComputedStyle(e), r = document.createRange(); r.selectNodeContents(e)
  const gap = Math.round(e.getBoundingClientRect().bottom - parseFloat(cs.paddingBottom) - parseFloat(cs.borderBottomWidth) - r.getBoundingClientRect().bottom)
  return gap >= 24 ? [{ el: 'fit', why: `blank ${gap} px below the content`, text: (e.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 60) }] : []
})
// a card grid or wrapping row (items [data-fit], details, article, figure, .ci, .st) at desktop width, as loaded: a row ending 24+ px short of its box is an empty column (an auto-fill slot, a lone card)
// a multi-column box (CSS columns) leaves its later columns empty when it holds few cards: the content must reach within 24 px of its right edge
const cols = () => innerWidth < 1280 ? [] : [...document.querySelectorAll('body *')].flatMap((g) => {
  const cs = getComputedStyle(g); if ((cs.columnCount === 'auto' && cs.columnWidth === 'auto') || !g.getClientRects().length || !g.children.length) return []
  const end = g.getBoundingClientRect().right - parseFloat(cs.paddingRight), right = Math.max(...[...g.children].map((c) => c.getBoundingClientRect().right)), short = Math.round(end - right)
  return short >= 24 ? [{ el: 'rows', why: `CSS columns end ${short} px short of their box (empty columns): use a stretching grid`, text: (g.className || g.tagName).toString().slice(0, 80) }] : []
})
// a stray element: absolutely placed outside its parent's box (a class shared by a chart dot and a legend mark), or text cut by a clipping box / the window edge
const stray = () => [...document.querySelectorAll('body *')].flatMap((e) => {
  if (e.closest('svg,#tip,script,style') || !e.getClientRects().length) return []   // a closed fold's body has no box; its summary is checked
  const cs = getComputedStyle(e), r = e.getBoundingClientRect(), out = []
  if (r.right <= 0 || r.bottom <= 0) return []   // parked off-screen on purpose: screen-reader-only text (.sr)
  if (cs.position === 'absolute' && cs.zIndex === 'auto' && e.parentElement) { const p = e.parentElement.getBoundingClientRect(), tol = 6   // a z-index = an overlay (menu, popover)
    if (r.left < p.left - tol || r.right > p.right + tol || r.top < p.top - tol || r.bottom > p.bottom + tol) out.push({ el: 'stray', why: `absolute element ${Math.round(r.left)},${Math.round(r.top)} outside its parent box ${Math.round(p.left)}-${Math.round(p.right)} x ${Math.round(p.top)}-${Math.round(p.bottom)}`, text: `${e.tagName.toLowerCase()}.${String(e.className)} in ${String(e.parentElement.className || e.parentElement.tagName)}`.slice(0, 120) }) }
  if (![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) return out
  if (r.right > innerWidth + 1 && !e.closest('.sc,.tw')) out.push({ el: 'clip', why: `text ends ${Math.round(r.right - innerWidth)} px past the window edge`, text: (e.innerText || '').trim().slice(0, 80) })
  for (let a = e.parentElement; a && a !== document.body; a = a.parentElement) {
    const as = getComputedStyle(a); if (/auto|scroll/.test(as.overflowX + as.overflowY)) break
    if (/hidden|clip/.test(as.overflowX) && r.right > a.getBoundingClientRect().right + 1) { out.push({ el: 'clip', why: `text cut ${Math.round(r.right - a.getBoundingClientRect().right)} px by ${a.tagName.toLowerCase()}.${String(a.className)} (overflow ${as.overflowX})`, text: (e.innerText || '').trim().slice(0, 80) }); break }
  }
  return out
})
const rows = () => innerWidth < 1280 ? [] : [...document.querySelectorAll('body *')].flatMap((g) => {
  const cs = getComputedStyle(g); if (!(/grid/.test(cs.display) || (/flex/.test(cs.display) && cs.flexWrap === 'wrap')) || !g.getClientRects().length || g.closest('details:not([open])') || g.classList.contains('msn')) return []   // packed masonry: own heights by design (the masonry gap check covers it)
  const kids = [...g.children].filter((c) => c.getClientRects().length && !/absolute|fixed/.test(getComputedStyle(c).position))
  if (!kids.length || !kids.some((c) => c.matches('[data-fit],details,article,figure,.ci,.st'))) return []
  if (kids.length < 2) { const r = kids[0].getBoundingClientRect(), short = Math.round(g.getBoundingClientRect().right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth) - r.right)   // a lone card in a grid row
    return /grid/.test(cs.display) && short >= 24 ? [{ el: 'rows', why: `a lone card ends ${short} px short of its grid (cards stretch: auto-fit)`, text: (g.className || g.tagName).toString().slice(0, 80) }] : [] }
  const end = g.getBoundingClientRect().right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth), rs = []   // a row: items whose heights overlap (a margin shifts one top)
  const nm = (c) => ((c.querySelector('.k,summary,h3') || {}).textContent || c.id || c.className).trim().replace(/\s+/g, ' ').slice(0, 30)
  for (const c of kids) { const r = c.getBoundingClientRect(), it = { n: nm(c), h: r.height, k: c.classList[0] || c.tagName }, row = rs.find((x) => r.top < x.bottom - 1 && r.bottom > x.top + 1); if (row) { row.right = Math.max(row.right, r.right); row.bottom = Math.max(row.bottom, r.bottom); row.ids.push(c.id || c.className); row.its.push(it) } else rs.push({ top: r.top, bottom: r.bottom, right: r.right, ids: [c.id || c.className], its: [it] }) }
  // an even grid (every card one width) that wrapped may end its last row short: leftover, no empty column; one short row still is
  const ws = kids.map((c) => c.getBoundingClientRect().width), even = /grid/.test(cs.display) && rs.length > 1 && Math.max(...ws) - Math.min(...ws) < 1
  const last = rs.reduce((a, x) => (x.right < a.right ? x : a)), short = even ? 0 : Math.round(end - last.right)
  // vertical: like tiles (one class) side by side end within 48 px of each other; tiles of different classes may differ (a fixed-height trend beside flag cards)
  const tall = rs.flatMap((x) => [...new Set(x.its.map((i) => i.k))].map((k) => x.its.filter((i) => i.k === k)).filter((g) => g.length > 1)).map((g) => ({ g, d: Math.round(Math.max(...g.map((i) => i.h)) - Math.min(...g.map((i) => i.h))) })).filter((y) => y.d > 48)
  return (short >= 24 ? [{ el: 'rows', why: `a card row ends ${short} px short of its box (an empty column)`, text: `${g.className || g.tagName}: ${last.ids.join(', ')}`.slice(0, 120) }] : [])
    .concat(tall.map((y) => ({ el: 'rows', why: `card heights in one row differ by ${y.d} px (max 48): restructure the row`, text: y.g.map((i) => `${i.n} ${Math.round(i.h)} px`).join(' | ').slice(0, 160) })))
})
// an svg drawn over a sibling tile (a stretched flex tile's svg sized from its aspect ratio), any width: svg boxes vs the other tiles of its grid / flex box
const svgs = () => [...document.querySelectorAll('body *')].flatMap((g) => {
  if (!/grid|flex/.test(getComputedStyle(g).display) || !g.getClientRects().length) return []
  const kids = [...g.children].filter((c) => c.getClientRects().length && !/absolute|fixed/.test(getComputedStyle(c).position)), out = []
  for (const c of kids) for (const s of c.querySelectorAll('svg')) {
    if (s.parentElement.closest('svg') || !s.getClientRects().length) continue
    const r = s.getBoundingClientRect().toJSON()   // what shows: cut by each clipping box up to its tile
    for (let e = s.parentElement; e; e = e === c ? null : e.parentElement) if (getComputedStyle(e).overflow !== 'visible') { const q = e.getBoundingClientRect(); r.left = Math.max(r.left, q.left); r.top = Math.max(r.top, q.top); r.right = Math.min(r.right, q.right); r.bottom = Math.min(r.bottom, q.bottom) }
    r.width = r.right - r.left; r.height = r.bottom - r.top; if (r.width <= 0 || r.height <= 0) continue
    for (const o of kids) { if (o === c) continue; const q = o.getBoundingClientRect()
      if (r.left + 1 < q.right && q.left + 1 < r.right && r.top + 1 < q.bottom && q.top + 1 < r.bottom) out.push({ el: 'svg', why: `svg ${Math.round(r.width)}x${Math.round(r.height)} px in one tile draws over a sibling tile (size it from its tile: absolute inset 0)`, text: `${String(c.className || c.tagName)} x ${String(o.className || o.tagName)}`.slice(0, 120) }) }
  }
  return out
})
// links never navigate the page away (owner, 2026-11-17): the kit's own pages (relative, file:) open in the page drawer (data-dw);
// web URLs (MR, task, doc) in a new tab; '#' anchors and app links (vscode:, mailto:) stay as they are
const links = () => [...document.querySelectorAll('a[href]')].flatMap((a) => {
  const h = a.getAttribute('href') || '', web = /^https?:/i.test(h), app = /^[a-z][a-z0-9+.-]*:/i.test(h) && !web && !/^file:/i.test(h)
  if (h.startsWith('#') || app || a.hasAttribute('data-dw') || (web && a.target === '_blank')) return []
  return [{ el: 'link', why: web ? 'a web link opens in this tab: target=_blank' : 'a link to a kit page navigates away: open it in the page drawer (data-dw)', text: `${a.textContent.trim().slice(0, 40)} -> ${h.slice(0, 80)}` }]
})
window.__uic = { openAll, settle, scan, layout, fit, cols, stray, rows, svgs, links }
})()
