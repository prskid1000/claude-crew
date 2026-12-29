// thoughts.js: the dashboard's "Running now" section: a row per agent with its latest thought, a panel per agent, the last ones ended.
// Usage: inlined into the page by dash_page.py; it asks /api/running (kitbag_serve.py -> thoughts.py) every POLL ms while the page is
// seen and the Now tab is open. The answers live in this page's memory only.
// Sections: L6-114 page

// ---- page: the rows, the poll, the panel
;(function () {
  if (typeof document === 'undefined') return
  var d = document, sec = d.getElementById('sec-now')
  if (!sec) return
  var POLL = 3000, LATE = 15000, old = window.KC_THOUGHTS
  if (old && old.off) old.off()   // the page was swapped in place: the last answer stands until the next one
  var X = window.KC_THOUGHTS = { j: old ? old.j : null, got: old ? old.got : 0, skew: old ? old.skew : 0 }
  var list = sec.querySelector('.thl'), fin = sec.querySelector('.thd'), note = sec.querySelector('.thn'), cnt = sec.querySelector('.cnt'), R = {}, P = null, stop = false, tm, ck, began = Date.now()
  var el = function (tag, cls, text) { var e = d.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e }
  var put = function (e, t) { if (e.textContent !== t) e.textContent = t }
  var now = function () { return Date.now() + X.skew }
  var hm = function (t, s) { var x = new Date(t), z = function (n) { return ('0' + n).slice(-2) }; return z(x.getHours()) + ':' + z(x.getMinutes()) + (s ? ':' + z(x.getSeconds()) : '') }
  var span = function (ms) { var s = Math.max(0, Math.round(ms / 1000)), m = Math.floor(s / 60); return s < 60 ? s + ' s' : m < 60 ? m + ' min' : Math.floor(m / 60) + ' h ' + m % 60 + ' min' }
  var who = function (a) { return a.agent + (a.run && a.run !== a.agent ? ' · ' + a.run : '') }
  var brief = function (t) { var n = sec.clientWidth < 860 ? 170 : 330; return t.length <= n ? t : t.slice(0, t.lastIndexOf(' ', n)) + ' …' }   // about 3 lines; the panel has it all
  // ---- rows: an agent's row, the clocks, the list
  function press(e, id) { e.tabIndex = 0; e.setAttribute('role', 'button'); e.onclick = function () { open(id) }; e.onkeydown = function (k) { if (k.key === 'Enter' || k.key === ' ') { k.preventDefault(); open(id) } } }

  function row(a) {
    var r = R[a.id]
    if (!r) {
      r = R[a.id] = { box: el('div', 'thr f'), name: el('b'), who: el('small'), main: el('p', 'thm'), past: el('ul', 'tho'), ago: el('b'), work: el('span', 'thg') }
      var w = el('div', 'tha'), t = el('div', 'thw'), c = el('div', 'tht'); r.who.translate = false; r.up = el('span')
      w.append(r.name, r.who, el('span', 'chip', a.kind)); t.append(r.main, r.past); c.append(r.ago, r.work, r.up); r.box.append(w, t, c); press(r.box, a.id)
    }
    put(r.name, a.name); put(r.who, who(a))
    var wait = a.state === 'wait', w0 = wait ? { at: 'w' + a.at, text: 'Waiting for: ' + (a.waits || 'its next message') } : a.words[0], past = wait ? a.words.slice(0, 3) : a.words.slice(1)
    var k = w0 ? w0.at + w0.text : ''
    if (r.k !== k) {
      put(r.main, w0 ? brief(w0.text) : 'No words from it yet'); r.main.className = 'thm' + (w0 ? '' : ' no')
      if (r.k !== undefined) { void r.main.offsetWidth; r.main.classList.add('thi') }   // a new thought fades in
      r.k = k; r.past.replaceChildren.apply(r.past, past.map(function (x) { var i = el('li', '', x.text); i.title = x.text; return i })); r.main.title = w0 ? w0.text : ''
    }
    r.a = a
    return r
  }
  function clocks() {
    var t = now(), late = X.got && Date.now() - X.got > LATE || !X.got && Date.now() - began > LATE
    Object.keys(R).forEach(function (i) {
      var r = R[i], a = r.a, w = a.words[0]
      put(r.ago, a.state === 'quiet' ? 'quiet for ' + span(t - a.at) : a.state === 'wait' ? 'waits ' + span(t - a.at) : w ? span(t - Date.parse(w.at)) + ' ago' : '')
      r.work.hidden = !(a.state === 'run' && a.busy && t - a.busy > 8000); put(r.work, 'working ' + span(t - a.busy)); put(r.up, 'since ' + hm(a.since))
    })
    sec.classList.toggle('old', !!late)
    if (late) say('The dashboard server has not answered since ' + hm(X.got || began) + (X.got ? '. These rows are from then.' : '.'), 'warn')
    else if (X.j) say(!X.j.agents.length ? 'No agent is running.' + (X.j.last ? ' The last one was active ' + span(t - X.j.last) + ' ago, at ' + hm(X.j.last) + '.' : '') : X.j.on ? '' : 'Thoughts are switched off (showThinkingSummaries): the rows show what the agents write.', X.j.agents.length ? 'm' : 'empty')
  }
  function say(t, c) { put(note, t); note.hidden = !t; note.className = 'thn ' + c }
  function show(j) {
    var ids = {}, cur = list.firstChild
    X.j = j
    j.agents.forEach(function (a) { ids[a.id] = 1; var b = row(a).box; if (b !== cur) list.insertBefore(b, cur); else cur = cur.nextSibling })
    Object.keys(R).forEach(function (i) { if (!ids[i]) { R[i].box.remove(); delete R[i] } })
    put(cnt, j.agents.length ? '(' + j.agents.length + (j.agents.length === 1 ? ' agent)' : ' agents)') : '')
    var k = JSON.stringify(j.done)
    if (X.dk !== k) {
      X.dk = k
      fin.replaceChildren.apply(fin, (j.done.length ? [el('h3', '', 'Finished in the last hours')] : []).concat(j.done.map(function (a) {
        var e = el('div', 'thf f'), n = el('span'), b = el('b', '', a.name); n.append(b); n.title = a.name + ' · ' + who(a)
        var t = el('span', '', (a.state === 'stopped' ? 'Stopped before its end' + (a.result ? ': ' : '') : '') + (a.result || (a.state === 'stopped' ? '' : 'Done'))); t.title = t.textContent
        e.append(n, t, el('span', '', hm(a.at) + ' · ' + span(a.at - a.since))); press(e, a.id); return e
      })))
    }
    clocks()
  }
  // ---- poll: /api/running while the page is seen
  function ask(u) { return fetch(u, { cache: 'no-store', signal: window.AbortSignal && AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined }).then(function (r) { if (!r.ok) throw r; return r.json() }) }
  function poll() {
    clearTimeout(tm)
    if (stop || d.hidden) return
    if (window.KC_TAB && KC_TAB !== 'now') { tm = setTimeout(poll, POLL); return }   // a tab switch that fails comes back here
    ask('/api/running').then(function (j) { if (stop) return; X.skew = j.now - Date.now(); X.got = Date.now(); show(j) }, function () {})
      .then(function () { if (P && !stop) return more() }).then(function () { clearTimeout(tm); if (!stop) tm = setTimeout(poll, POLL) })
  }

  // ---- panel: one agent's thoughts as a timeline, its task, links and screen
  function open(id) {
    if (P) return
    var D = el('dialog', 'tvp thp'), h = el('div', 'tvph'), t = el('div'), x = el('button', 'ga', 'Close')
    P = { id: id, D: D, name: el('b'), who: el('small'), task: el('p'), end: el('p'), links: el('p', 'thk'), list: el('ul', 'thz'), k: '' }
    x.type = 'button'; x.onclick = function () { D.close() }
    t.append(P.name, P.who); h.append(t, x); var b = el('div', 'thb'); b.append(P.task, P.end, P.links, P.list); D.append(h, b); d.body.append(D)
    D.onclick = function (e) { if (e.target === D) D.close() }
    D.onclose = function () { D.remove(); P = null; if (R[id]) R[id].box.focus() }
    put(P.task, 'Loading'); D.tabIndex = -1; D.showModal(); D.focus(); more()
  }
  function more() {
    var p = P
    return ask('/api/running?id=' + encodeURIComponent(p.id)).then(function (a) {
      if (P !== p) return
      var t = now(), on = a.state !== 'done' && a.state !== 'stopped'
      put(p.name, a.name); put(p.who, who(a) + ' · ' + a.kind + ' · ' + (on ? 'running for ' + span(t - a.since) : hm(a.since) + ' to ' + hm(a.at)))
      put(p.task, a.task ? 'Task: ' + a.task : ''); p.task.hidden = !a.task
      put(p.end, a.state === 'wait' ? 'Waiting for: ' + a.waits : a.state === 'stopped' ? 'Stopped before its end' : a.result ? 'Result: ' + a.result : ''); p.end.hidden = !p.end.textContent
      var S = window.KC_SCREENS, scr = S && S.open ? S.list.filter(function (s) { return s.id.split('|')[0] === a.agent }) : [], k = JSON.stringify([a.links, scr.map(function (s) { return s.id }), a.words])
      if (p.k === k) return
      p.k = k
      p.links.replaceChildren.apply(p.links, scr.map(function (s) { var b = el('button', 'ga', s.state === 'ended' ? 'Replay of its screen' : 'Live view of its screen'); b.type = 'button'; b.onclick = function () { p.D.close(); S.open(s.id) }; return b })
        .concat(a.links.map(function (l) { var e = el('a', 'chip', l.text); e.href = l.url; e.target = '_blank'; e.rel = 'noopener noreferrer'; return e })))
      p.list.replaceChildren.apply(p.list, a.words.length ? a.words.map(function (w) { var i = el('li'), z = el('time', '', hm(Date.parse(w.at), 1)); i.append(z, el('span', '', w.text)); return i }) : [el('li', '', 'No words from it yet')])
    }, function (r) { if (P === p && !p.k) put(p.task, r && r.status === 404 ? 'This agent is not known any more.' : 'The dashboard server does not answer.') })
  }
  d.addEventListener('visibilitychange', X.vis = function () { if (!d.hidden) poll() })
  X.off = function () { stop = true; clearTimeout(tm); clearInterval(ck); d.removeEventListener('visibilitychange', X.vis) }
  if (X.j) show(X.j)
  ck = setInterval(function () { if (!d.hidden) clocks() }, 1000)
  poll()
})()
