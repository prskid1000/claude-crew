// screens.js: the dashboard's "Test screens" section: a tile per test browser or phone, and one player for live and the last hour.
// Usage: inlined into the page by dash_page.py; it asks /api/screens, /api/screen and /api/screen-picture (kitbag_serve.py -> screens.py),
// only while the page is seen and the section is open and on screen. Pictures live in this page's memory, a few ahead, never stored.
// Sections: L6-52 time · L54-258 page

// ---- time: pure helpers (kitlib/tests/bossy_tests/test_screens.py runs them in node)
var KcTime = {
  SPEEDS: [0.5, 1, 2, 4, 8, 16, 32], STILL: 4000, GAP: 2000,
  at: function (ts, t) {   // index of the last picture at or before t, -1: none
    var a = 0, b = ts.length
    while (a < b) { var m = (a + b) >> 1; if (ts[m] <= t) a = m + 1; else b = m }
    return a - 1
  },
  gap: function (spans, t) {   // [from, to] of the gap t is in, to null: open to now; null: t is recorded
    for (var i = 0; i < spans.length; i++) {
      if (t < spans[i][0]) return [i ? spans[i - 1][1] : null, spans[i][0]]
      if (t <= spans[i][1]) return null
    }
    return spans.length ? [spans[spans.length - 1][1], null] : [null, null]
  },
  step: function (s, dt, d) {   // one move of the clock: s {t, speed, skip, held}, d {times, spans, oldest, now, live} -> {t, live, gap, lost}
    var t = s.t + dt * s.speed, r = { t: t, live: false, gap: null, lost: false }
    if (t < d.oldest) { r.t = d.oldest; r.lost = true; return r }
    if (d.live && t >= d.now - 1000) { r.t = d.now; r.live = true; return r }
    if (!d.live && t >= d.now) { r.t = d.now; r.end = true; return r }
    var g = KcTime.gap(d.spans, t)
    if (g) {   // a gap is said for 2 s, then passed: to its end, or to now when it is still open
      r.gap = g
      if ((s.held || 0) < KcTime.GAP) r.t = s.t
      else { r.t = g[1] || d.now; if (!g[1]) r[d.live ? 'live' : 'end'] = true }
      return r
    }
    if (s.skip) {
      var n = d.times[KcTime.at(d.times, t) + 1], e = d.spans.filter(function (x) { return x[0] <= t && t <= x[1] })[0]
      if (n === undefined || e && n > e[1]) n = e ? e[1] : t
      if (n - t > KcTime.STILL) r.t = n - 500
    }
    return r
  },
  ahead: function (s, ts, every, n) {   // the pictures the next n ticks will show: at 32x most are never fetched
    var out = [], i, k
    for (k = 0; k <= n; k++) { i = KcTime.at(ts, s.t + k * every * s.speed); if (i >= 0 && out.indexOf(ts[i]) < 0) out.push(ts[i]) }
    if (out.length < 2 && (i = KcTime.at(ts, s.t) + 1) < ts.length) out.push(ts[i])
    return out
  },
  faster: function (v, d) { var S = KcTime.SPEEDS, i = S.indexOf(v); return S[Math.max(0, Math.min(S.length - 1, (i < 0 ? 1 : i) + d))] },
  span: function (ms) {
    var s = Math.max(0, Math.round(ms / 1000)), m = Math.floor(s / 60)
    return s < 60 ? s + ' s' : m < 10 && s % 60 ? m + ' min ' + s % 60 + ' s' : m < 60 ? m + ' min' : Math.floor(m / 60) + ' h ' + m % 60 + ' min'
  }
}
if (typeof module === 'object') module.exports = KcTime

// ---- page: tiles and player
;(function () {
  if (typeof document === 'undefined') return
  var d = document, sec = d.getElementById('sec-screens')
  if (!sec) return
  var old = window.KC_SCREENS
  if (old && old.off) old.off()   // the page was swapped in place: the same tiles go on, pictures and all
  var X = window.KC_SCREENS = { tiles: old ? old.tiles : {}, list: old ? old.list : [], skew: old ? old.skew : 0 }
  var grid = sec.querySelector('.tvg'), note = sec.querySelector('.tvn'), cnt = sec.querySelector('.cnt'), P = null, timers = [], stop = false
  var now = function () { return Date.now() + X.skew }, span = KcTime.span
  var hm = function (t, s) { var x = new Date(t), z = function (n) { return ('0' + n).slice(-2) }; return z(x.getHours()) + ':' + z(x.getMinutes()) + (s ? ':' + z(x.getSeconds()) : '') }
  var el = function (tag, cls, text) { var e = d.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e }
  var put = function (e, t) { if (e.textContent !== t) e.textContent = t }
  var keep = function (k, v) { try { if (v === undefined) return JSON.parse(localStorage.getItem('kc-scr-' + k)); localStorage.setItem('kc-scr-' + k, JSON.stringify(v)) } catch (x) { return null } }
  var RES = { PASS: ['ok', 'Passed'], PASS_WITH_NOTE: ['ok', 'Passed, with a note'], FAIL: ['bad', 'Failed'], NOT_TESTED: ['warn', 'Not tested'], PENDING: ['', 'Not done'], OUT_OF_SCOPE: ['', 'Out of scope'], RUNNING: ['s-act', 'Running'], DONE: ['', 'Done'] }
  var STATE = { live: ['ok', 'Live'], hidden: ['warn', 'Signing in'], away: ['warn', 'No picture'], paused: ['warn', 'Not recording'], ended: ['', 'Ended'] }
  function chip(e, r) { r = r || ['', '']; var c = 'chip ' + r[0]; if (e.className !== c) e.className = c; put(e, r[1]) }
  function ask(u) { return fetch(u, { cache: 'no-store' }).then(function (r) { if (!r.ok) throw r; return r.json() }) }
  function picture(id, t) {
    return fetch('/api/screen-picture?id=' + encodeURIComponent(id) + '&t=' + t, { cache: 'no-store' }).then(function (r) { if (!r.ok) throw r; return r.blob() }).then(function (b) { return createImageBitmap(b) })
  }
  function draw(c, b) { if (c.width !== b.width || c.height !== b.height) { c.width = b.width; c.height = b.height } c.getContext('2d').drawImage(b, 0, 0) }   // the old picture stands until the new one is there: no flicker

  // the times of one screen, in words
  function times(s) {
    var n = s.state === 'ended' ? s.end : now(), a = span(n - s.since) + (s.state === 'ended' ? ' in all' : ' so far')
    if (s.state === 'ended') return a + ' · ended ' + hm(s.end)
    if (!s.until) return a + ' · no usual time yet'
    return a + (s.until > n ? ' · usually ' + span(s.until - n) + ' left' : ' · ' + span(n - s.until) + ' over the usual time')
  }
  function tile(s) {
    var t = X.tiles[s.id]
    if (!t) {
      t = X.tiles[s.id] = { box: el('button', 'tvt f') }; t.box.type = 'button'
      var p = el('span', 'tvv'); t.c = el('canvas'); t.say = el('span', 'tvs'); p.append(t.c, t.say)
      var h = el('span', 'tvh'); t.name = el('b'); t.chip = el('span'); h.append(t.name, t.chip)
      t.what = el('span', 'tvw'); t.time = el('span', 'tvw m'); t.bar = el('span', 'tvb')
      t.box.append(p, h, t.what, t.bar, t.time)
    }
    t.box.onclick = function () { open(s.id) }
    put(t.name, s.name); chip(t.chip, STATE[s.state]); put(t.what, [s.task, s.check].filter(Boolean).join(' · ') || s.run || ''); t.what.title = t.what.textContent
    t.box.title = s.name + (s.run ? ' · ' + s.run : '') + '\n' + (s.where || '') + '\nClick to enlarge, pause and play the last hour'
    put(t.say, s.why || (s.last ? '' : 'Waiting for the first picture')); t.box.classList.toggle('off', !!s.why && s.state !== 'ended')
    var done = s.done || [], k = done.join()
    if (t.k !== k) { t.k = k; t.bar.replaceChildren.apply(t.bar, done.map(function (r) { return el('i', (RES[r] || RES.DONE)[0]) })); t.bar.title = done.length ? done.length + ' checks finished' : 'No check finished yet' }
    t.s = s
    return t
  }
  function pictures() {
    X.list.forEach(function (s) {
      var t = X.tiles[s.id]
      if (!s.last || t.shown === s.last || t.busy || s.state === 'hidden') return
      t.busy = true; var w = s.last
      picture(s.id, w).then(function (b) { draw(t.c, b); b.close(); t.shown = w }, function () {}).then(function () { t.busy = false })
    })
  }
  function slow(t) { X.slow = t; put(cnt, [X.cnt, t].filter(Boolean).join(' · ')) }   // in the title: the tiles do not move
  function show(j) {
    if (j.slow && !j.screens.length && X.list.length) return slow(j.slow)   // the recorder runs but no answer is kept: this page's tiles stay
    X.skew = j.now - Date.now(); X.list = j.screens
    var ids = {}, n = 0, cur = grid.firstChild
    j.screens.forEach(function (s) { ids[s.id] = 1; n += s.state !== 'ended'; var b = tile(s).box; if (b !== cur) grid.insertBefore(b, cur); else cur = cur.nextSibling })
    Object.keys(X.tiles).forEach(function (i) { if (!ids[i]) { X.tiles[i].box.remove(); delete X.tiles[i] } })
    var e = j.screens.length - n
    X.cnt = n || e ? '(' + [n ? n + ' open' : '', e ? e + ' ended in the last hour' : ''].filter(Boolean).join(' · ') + ')' : ''; slow(j.slow || '')
    put(note, j.screens.length ? j.note || '' : j.note || 'No test browser or phone is running'); note.hidden = !note.textContent; note.className = 'tvn ' + (j.screens.length ? 'sm' : 'empty')
    clocks(); pictures()
  }
  function clocks() { X.list.forEach(function (s) { put(X.tiles[s.id].time, times(s)) }) }
  function seen() { if (d.hidden || !sec.open) return false; var r = sec.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight }
  var fails = 0
  function poll() {
    if (stop) return
    var wait = 1000
    if (d.hidden || !P && !seen()) return timers[0] = setTimeout(poll, 500)
    ask('/api/screens').then(function (j) { fails = 0; if (!stop) show(j) }, function () { if (++fails > 2 && !stop) { slow('updating is slow'); wait = 5000 } })
      .then(function () { if (!stop) timers[0] = setTimeout(poll, wait) })
  }

  // ---- player: live and the last hour, one clock
  var ICON = { play: 'M7 5v14l12-7z', pause: 'M7 5h4v14H7zM13 5h4v14h-4z', back: 'M12 6V2L6 7l6 5V8a5 5 0 1 1-5 5H5a7 7 0 1 0 7-7z', fwd: 'M12 6V2l6 5-6 5V8a5 5 0 1 0 5 5h2a7 7 0 1 1-7-7z', x: 'M6 6l12 12M18 6L6 18' }
  function button(ic, label, fn, cls) {
    var b = el('button', cls || 'ib'); b.type = 'button'; b.title = label; b.setAttribute('aria-label', label.replace(/ \(.*/, '')); b.onclick = function () { fn(); b.blur() }
    if (ICON[ic]) b.innerHTML = '<svg viewBox="0 0 24 24" width=18 height=18 aria-hidden=true><path d="' + ICON[ic] + '" ' + (ic === 'x' ? 'fill=none stroke=currentColor stroke-width=2 stroke-linecap=round' : 'fill=currentColor') + ' /></svg>'; else b.textContent = ic
    return b
  }
  X.open = open   // thoughts.js: an agent's panel opens its screen
  function open(id) {
    if (P) return
    var s = X.list.filter(function (x) { return x.id === id })[0]
    if (!s) return
    var D = el('dialog', 'tvp'), on = s.state !== 'ended'
    P = { id: id, dlg: D, t: on ? now() : s.start, live: on, play: true, speed: on ? 1 : keep('speed') || 1, skip: !!keep('skip'), held: 0, buf: new Map(), get: {}, data: { times: [], spans: [], steps: [], marks: [], oldest: 0 }, shown: 0, order: keep('order') || 'slow' }
    var head = el('header', 'tvph'); P.name = el('b'); P.chip = el('span'); P.what = el('span', 'm'); head.append(P.name, P.chip, P.what, button('x', 'Close (Esc)', function () { D.close() }))
    var stage = el('div', 'tvps'); P.c = el('canvas'); P.say = el('div', 'tvs'); stage.append(P.c, P.say)
    P.bar = el('div', 'tvpb'); P.bar.tabIndex = 0; P.bar.setAttribute('role', 'slider'); P.bar.setAttribute('aria-label', 'Time'); P.segs = el('div', 'tvpg'); P.knob = el('i', 'tvpk'); P.bar.append(P.segs, P.knob)
    P.from = el('span'); P.at = el('b'); P.to = el('span'); var scale = el('div', 'tvpt m'); scale.append(P.from, P.at, P.to)
    var row = el('div', 'tvpc'); P.pp = button('pause', 'Pause (space)', toggle)
    P.sp = el('select'); P.sp.title = 'Speed (< and >)'; P.sp.setAttribute('aria-label', 'Speed'); KcTime.SPEEDS.forEach(function (v) { var o = el('option', '', v + 'x'); o.value = v; P.sp.append(o) }); P.sp.onchange = function () { speed(+P.sp.value); P.sp.blur() }
    P.lv = button('Live', 'Go to now (L)', live, 'tvlv'); P.sk = button('Skip still parts', 'Pass over parts longer than 4 s where nothing on the screen changed', function () { P.skip = !P.skip; keep('skip', P.skip); paint() }, 'ga')
    row.append(button('back', '10 s back (left arrow)', function () { jump(-1e4) }), P.pp, button('fwd', '10 s forward (right arrow)', function () { jump(1e4) }), P.sp, P.lv, P.sk)
    var side = el('aside', 'tvpl'); P.sum = el('div', 'tvpu'); P.ord = button('', 'Change the order', function () { P.order = P.order === 'slow' ? 'time' : 'slow'; keep('order', P.order); P.lk = ''; steps() }, 'ga'); P.ol = el('div', 'tvpo'); side.append(P.sum, P.ord, P.ol)
    var main = el('div', 'tvpm'); main.append(stage, P.bar, scale, row); var body = el('div', 'tvpy'); body.append(main, side); D.append(head, body); d.body.append(D)
    D.addEventListener('close', function () { P.buf.forEach(function (b) { b.close() }); clearInterval(P.tk); clearTimeout(P.pl); D.remove(); P = null })
    D.addEventListener('click', function (x) { if (x.target === D) D.close() })
    drag(); D.showModal(); D.focus(); P.last = Date.now(); P.tk = setInterval(tick, 200); more(); paint()
  }
  function more() {   // the times and steps since the last answer; at live it is also the picture's pace
    if (d.hidden) return P.pl = setTimeout(more, 500)   // nobody looks
    var me = P, dt = me.data, last = dt.times[dt.times.length - 1] || 0
    ask('/api/screen?id=' + encodeURIComponent(me.id) + '&after=' + last).then(function (j) {
      if (P !== me) return
      X.skew = j.now - Date.now(); while (dt.times.length > 1 && dt.times[1] <= j.oldest) dt.times.shift()
      dt.times = dt.times.concat(j.times); dt.spans = j.spans; dt.steps = j.steps; dt.marks = j.marks; dt.oldest = j.oldest; dt.s = j.screen; dt.err = 0; line(); steps()
    }, function () { dt.err = (dt.err || 0) + 1 }).then(function () { if (P === me) me.pl = setTimeout(more, dt.err ? 3000 : me.live ? 500 : 2000) })
  }
  function world() { var s = P.data.s, on = s && s.state !== 'ended', sp = P.data.spans, z = sp[sp.length - 1]
    if (on && s.state === 'live' && z && !P.data.err) sp = sp.slice(0, -1).concat([[z[0], Math.max(z[1], now())]])   // the last answer is up to 2 s old
    return { times: P.data.times, spans: sp, oldest: P.data.oldest, live: on, now: on || !s ? now() : s.end } }
  function tick() {
    var n = Date.now(), dt = Math.min(1000, n - P.last); P.last = n
    if (!P.data.s || d.hidden) return
    var w = world()
    if (P.live && !w.live) { P.live = false; P.play = false; P.t = w.now }
    if (P.live) P.t = w.now
    else if (P.play && !P.drag) {
      var r = KcTime.step(P, dt, w); P.held = r.gap ? P.held + dt : 0; P.t = r.t
      if (r.live) live(); else if (r.end) P.play = false
      if (r.lost) P.lost = n + 5000
    } else if (P.t < w.oldest) { P.t = w.oldest; P.lost = n + 5000 }
    load(w); paint()
  }
  function load(w) {
    var me = P, every = 200, i = KcTime.at(w.times, P.t), want = i < 0 ? 0 : w.times[i], g = P.live ? null : KcTime.gap(w.spans, P.t)
    var need = P.live || !P.play ? (want ? [want] : []) : KcTime.ahead(P, w.times, every, 8)
    if (P.buf.has(want) && P.shown !== want) { draw(P.c, P.buf.get(want)); P.shown = want }
    P.buf.forEach(function (b, k) { if (need.indexOf(k) < 0) { b.close(); P.buf.delete(k) } })
    need.forEach(function (t) {
      if (P.buf.has(t) || P.get[t] || t === P.shown || Object.keys(P.get).length > 3) return
      P.get[t] = 1; picture(P.id, t).then(function (b) { if (P === me) me.buf.set(t, b); else b.close() }, function () {}).then(function () { delete me.get[t] })
    })
    var s = P.data.s, late = n5(), down = P.live && P.data.err > 1
    put(P.say, down ? 'Updating is slow. This is the last picture.' : late ? 'That moment is no longer kept. This is the oldest picture.' : g && !g[0] && !g[1] ? (w.live ? s.why || 'Waiting for the first picture' : 'Nothing was recorded for this screen') : g ? 'No pictures ' + (g[0] ? 'from ' + hm(g[0], 1) : 'before ' + hm(g[1], 1)) + (g[0] && g[1] ? ' to ' + hm(g[1], 1) : '') + (gapWhy(g) || '') : P.live && s.why ? s.why : !P.shown ? 'Loading' : '')
    P.say.classList.toggle('low', !!late); P.c.classList.toggle('dim', !!g || P.live && !!s.why || down)
  }
  function n5() { return P.lost && Date.now() < P.lost }
  function gapWhy(g) { var m = P.data.marks.filter(function (x) { return x.kind === 'gap' && g[0] && Math.abs(x.t - g[0]) < 3000 })[0]; return m ? ': ' + m.label : '' }
  function paint() {
    var w = world(), s = P.data.s || X.list.filter(function (x) { return P && x.id === P.id })[0]; if (!s) return
    put(P.name, s.name); put(P.what, [s.run, s.task, s.check].filter(Boolean).join(' · ')); P.what.title = P.what.textContent
    var behind = w.now - P.t, a = w.oldest || s.start, len = Math.max(1000, w.now - a), pct = Math.max(0, Math.min(100, 100 * (P.t - a) / len))
    chip(P.chip, P.live && P.data.err > 1 ? STATE.away : P.live ? STATE[s.state] : ['slate', s.state === 'ended' ? 'Replay' : span(behind) + ' behind'])
    P.knob.style.left = pct + '%'; put(P.from, hm(a)); put(P.at, hm(P.t, 1)); put(P.to, w.live ? 'now' : hm(w.now))
    P.bar.setAttribute('aria-valuemin', 0); P.bar.setAttribute('aria-valuemax', Math.round(len / 1000)); P.bar.setAttribute('aria-valuenow', Math.round((P.t - a) / 1000)); P.bar.setAttribute('aria-valuetext', hm(P.t, 1))
    var ic = P.play ? 'pause' : 'play'; if (P.ic !== ic) { P.ic = ic; P.pp.querySelector('path').setAttribute('d', ICON[ic]); P.pp.title = (P.play ? 'Pause' : 'Play') + ' (space)'; P.pp.setAttribute('aria-label', P.play ? 'Pause' : 'Play') }
    if (+P.sp.value !== P.speed && d.activeElement !== P.sp) P.sp.value = P.speed
    P.lv.disabled = !w.live; P.lv.setAttribute('aria-pressed', P.live); P.sk.setAttribute('aria-pressed', P.skip)
    P.ol.querySelectorAll('button').forEach(function (b) { b.classList.toggle('on', P.t >= +b.dataset.a && P.t < +b.dataset.b) })
  }
  function line() {   // recorded parts, finished checks, page changes; redrawn only when they changed
    var w = world(), a = w.oldest, len = Math.max(1000, w.now - a), x = function (t) { return Math.max(0, Math.min(100, 100 * (t - a) / len)) }, k = JSON.stringify([w.spans.length, P.data.marks.length, P.data.steps, Math.round(w.now / 5000)])
    if (P.bk === k) return
    P.bk = k; var out = []
    w.spans.forEach(function (s) { var e = el('i', 'rec'); e.style.left = x(s[0]) + '%'; e.style.width = Math.max(0.2, x(s[1]) - x(s[0])) + '%'; out.push(e) })
    P.data.marks.forEach(function (m) { if (m.kind !== 'page') return; var e = el('i', 'pg'); e.style.left = x(m.t) + '%'; e.title = hm(m.t, 1) + ' ' + m.label; out.push(e) })
    P.data.steps.forEach(function (s) { if (!s.to) return; var r = RES[s.res] || RES.DONE, e = el('i', 'ck ' + r[0]); e.style.left = x(s.from) + '%'; e.style.width = Math.max(0.4, x(s.to) - x(s.from)) + '%'; e.title = s.name + ': ' + r[1] + ', ' + span(s.to - s.from); out.push(e) })
    P.segs.replaceChildren.apply(P.segs, out)
  }
  function steps() {
    var s = P.data.s, l = P.data.steps, k = JSON.stringify([l, P.order])
    put(P.sum, (l.length ? '' : 'No check finished in this hour · ') + times(s) + (l.length && l.length < s.done.length ? ' · older checks are not listed' : ''))
    put(P.ord, P.order === 'slow' ? 'Slowest first' : 'In order'); P.ord.hidden = l.length < 2
    if (P.lk === k) return
    P.lk = k; var took = function (x) { return (x.to || now()) - x.from }
    l = l.slice().sort(P.order === 'slow' ? function (a, b) { return took(b) - took(a) } : function (a, b) { return a.from - b.from })
    P.ol.replaceChildren.apply(P.ol, l.map(function (x) {
      var b = el('button', 'tvpi'), c = el('span'), h = el('span', 'tvh'); b.type = 'button'; b.dataset.a = x.from; b.dataset.b = x.to || 9e15; chip(c, RES[x.res] || RES.DONE); h.append(el('b', '', x.name), c)
      b.append(h, el('span', 'm', hm(x.from) + ' · took ' + span(took(x)) + (x.usual ? ' · usually ' + span(x.usual) : ' · no usual time yet')))
      b.title = 'Play from ' + hm(x.from, 1); b.onclick = function () { seek(x.from); P.play = true; b.blur() }
      return b
    }))
  }
  function toggle() { if (P.live) { P.live = false; P.play = false; P.t = now() } else { if (!P.play && !world().live && P.t >= world().now) P.t = world().oldest; P.play = !P.play } if (P.play) speed(P.speed); paint() }
  function live() { if (!world().live) return; P.live = true; P.play = true; P.speed = 1; paint() }   // the remembered speed stays for the next replay
  function seek(t) { var w = world(); P.held = 0; P.lost = 0; if (P.live) { P.live = false; P.speed = keep('speed') || 1 } P.t = Math.max(w.oldest, Math.min(w.now, t)); if (w.live && P.t >= w.now - 1000) live(); load(w); paint() }
  function jump(ms) { if (P.live && ms > 0) return; seek(P.t + ms) }
  function speed(v) { P.speed = v; keep('speed', v); paint() }
  function drag() {
    var to = function (x) { var r = P.bar.getBoundingClientRect(), w = world(); seek(w.oldest + (w.now - w.oldest) * Math.max(0, Math.min(1, (x.clientX - r.left) / r.width))) }
    P.bar.onpointerdown = function (x) { P.drag = true; P.bar.setPointerCapture(x.pointerId); to(x) }
    P.bar.onpointermove = function (x) { if (P.drag) to(x) }
    P.bar.onpointerup = P.bar.onpointercancel = function () { P.drag = false }
  }
  function keys(x) {
    if (!P || x.ctrlKey || x.altKey || x.metaKey) return
    var k = x.key, did = true
    if (k === ' ') { if (/^(BUTTON|SELECT)$/.test(x.target.nodeName)) return; toggle() } else if (k === 'ArrowLeft') jump(-1e4); else if (k === 'ArrowRight') jump(1e4)
    else if (k === 'l' || k === 'L') live(); else if (k === '<' || k === '>') { if (P.live && k === '<') { P.live = false; P.t = now() - 1500 } if (!P.live) speed(KcTime.faster(P.speed, k === '>' ? 1 : -1)) } else did = false
    if (did) { x.preventDefault(); x.stopPropagation() }
  }
  d.addEventListener('keydown', keys, true)
  X.off = function () { stop = true; timers.forEach(clearTimeout); clearInterval(X.ck) }
  if (X.list.length) { grid.replaceChildren(); show({ now: now(), screens: X.list }) }
  X.ck = setInterval(function () { if (seen()) clocks() }, 1000); poll()
})()
