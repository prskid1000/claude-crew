// thoughts.js: the dashboard's "Running now" section: the Runs tab's tree (session, run) with a row per agent and its latest thought, a panel per agent, the last ones ended.
// Usage: inlined into the page by dash_page.py; it asks /api/running (kitbag_serve.py -> thoughts.py) every POLL ms while the page is
// seen and the Now tab is open. The answers live in this page's memory only.
// Sections: L6-164 page

// ---- page: the rows, the poll, the panel
;(function () {
  if (typeof document === 'undefined') return
  var d = document, sec = d.getElementById('sec-now')
  if (!sec) return
  var POLL = 3000, LATE = 15000, old = window.KC_THOUGHTS
  if (old && old.off) old.off()   // the page was swapped in place: the last answer stands until the next one
  var X = window.KC_THOUGHTS = { j: old && old.j && old.j.tree ? old.j : null, got: old ? old.got : 0, skew: old ? old.skew : 0 }
  var list = sec.querySelector('.thl'), fin = sec.querySelector('.thd'), note = sec.querySelector('.thn'), cnt = sec.querySelector('.cnt'), R = {}, G = {}, P = null, stop = false, tm, ck, began = Date.now()
  var el = function (tag, cls, text) { var e = d.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e }
  var put = function (e, t) { if (e.textContent !== t) e.textContent = t }
  var now = function () { return Date.now() + X.skew }
  var hm = function (t, s) { var x = new Date(t), z = function (n) { return ('0' + n).slice(-2) }; return z(x.getHours()) + ':' + z(x.getMinutes()) + (s ? ':' + z(x.getSeconds()) : '') }
  var span = function (ms) { var s = Math.max(0, Math.round(ms / 1000)), m = Math.floor(s / 60); return s < 60 ? s + ' s' : m < 60 ? m + ' min' : Math.floor(m / 60) + ' h ' + m % 60 + ' min' }
  var who = function (a) { return a.agent + (a.run && a.run !== a.agent ? ' · ' + a.run : '') }
  var brief = function (t) { var n = sec.clientWidth < 860 ? 170 : 330; return t.length <= n ? t : t.slice(0, t.lastIndexOf(' ', n)) + ' …' }   // about 3 lines; the panel has it all
  function fresh(e, cls) { e.className = cls; void e.offsetWidth; e.classList.add('thi') }   // new words fade in
  // ---- groups: a session's and a run's row; the fold, its arrow and its memory are the Runs tab's (.rgg, .rtg, kcFold)
  function group(j, lv, seen) {
    var g = G[j.id]
    seen[j.id] = 1
    if (!g) {
      g = G[j.id] = { box: el('div', 'rgg'), name: el('button', 'rtg'), run: el('small', '', j.run || ''), cnt: el('small'), up: el('span', 'tht'), last: el('p', 'thx') }
      var h = el('div', 'gk rgh rr'), n = el('span', 'gn')
      g.box.dataset.g = j.id; g.name.type = 'button'; g.name.setAttribute('aria-expanded', true); h.style.setProperty('--lv', lv); g.run.translate = false; g.run.hidden = !j.run
      n.append(g.name); if (!lv) n.append(el('span', 'chip k-session', 'coordinator')); n.append(g.run, g.cnt); h.append(n, g.up, g.last); g.box.append(h)
      if (window.kcFold) kcFold(g.box)
    }
    g.j = j; put(g.name, j.name)
    return g
  }
  function said(g, as) {   // a folded group's one line: the newest words in it
    var w = as.filter(function (a) { return a.words[0] }).sort(function (a, b) { return Date.parse(b.words[0].at) - Date.parse(a.words[0].at) })[0], t = w ? w.words[0].text : ''
    if (g.last.textContent !== t) { fresh(g.last, 'thx'); put(g.last, t) }
  }
  function count(as) {
    var n = function (s) { return as.filter(function (a) { return a.state === s }).length }
    var xs = [[n('run'), 'working'], [n('quiet'), 'quiet'], [n('wait'), 'waiting']].filter(function (x) { return x[0] }).map(function (x) { return x.join(' ') })
    return (xs.length > 1 ? as.length + ' agents · ' : '') + xs.join(' · ')
  }
  function fill(box, kids, first) {   // in this order; what stands right is not touched
    var cur = first ? first.nextSibling : box.firstChild
    kids.forEach(function (b) { if (b !== cur) box.insertBefore(b, cur); else cur = cur.nextSibling })
  }
  function sift() {   // the page's filter box on what came after its last key, and on the groups
    var q = d.getElementById('q'), v = q ? q.value.toLowerCase() : ''
    sec.querySelectorAll('.f').forEach(function (e) { e.hidden = !!v && (e.textContent + ' ' + (e.dataset.q || '')).toLowerCase().indexOf(v) < 0 })
    Object.keys(G).forEach(function (i) { G[i].box.hidden = !!v && !G[i].box.querySelector('.f:not([hidden])') })
  }
  // ---- rows: an agent's row, the clocks, the list
  function press(e, id) { e.tabIndex = 0; e.setAttribute('role', 'button'); e.onclick = function () { open(id) }; e.onkeydown = function (k) { if (k.key === 'Enter' || k.key === ' ') { k.preventDefault(); open(id) } } }

  function row(a) {
    var r = R[a.id]
    if (!r) {
      r = R[a.id] = { box: el('div', 'thr f'), name: el('b'), who: el('small'), chip: el('span', 'chip', a.kind), main: el('p', 'thm'), past: el('ul', 'tho'), ago: el('b'), work: el('span', 'thg') }
      var w = el('div', 'tha'), t = el('div', 'thw'), c = el('div', 'tht'); r.who.translate = false; r.up = el('span')
      w.append(r.name, r.who, r.chip); t.append(r.main, r.past); c.append(r.ago, r.work, r.up); r.box.append(w, t, c); press(r.box, a.id)
    }
    put(r.name, a.name)
    var wait = a.state === 'wait', w0 = wait ? { at: 'w' + a.at, text: 'Waiting for: ' + (a.waits || 'its next message') } : a.words[0], past = wait ? a.words.slice(0, 3) : a.words.slice(1)
    var k = w0 ? w0.at + w0.text : ''
    if (r.k !== k) {
      put(r.main, w0 ? brief(w0.text) : 'No words from it yet'); var c0 = 'thm' + (w0 ? '' : ' no')
      if (r.k !== undefined) fresh(r.main, c0); else r.main.className = c0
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
    Object.keys(G).forEach(function (i) { var g = G[i]; put(g.up, g.j.since ? 'for ' + span(t - g.j.since) : '') })
    sec.classList.toggle('old', !!late)
    if (late) say('The dashboard server has not answered since ' + hm(X.got || began) + (X.got ? '. These rows are from then.' : '.'), 'warn')
    else if (X.j) say(!X.j.agents.length ? 'No agent is running.' + (X.j.last ? ' The last one was active ' + span(t - X.j.last) + ' ago, at ' + hm(X.j.last) + '.' : '') : X.j.on ? '' : 'Thoughts are switched off (showThinkingSummaries): the rows show what the agents write.', X.j.agents.length ? 'm' : 'empty')
  }
  function say(t, c) { put(note, t); note.hidden = !t; note.className = 'thn ' + c }
  function show(j) {
    var ids = {}, seen = {}, by = {}, at = d.activeElement
    X.j = j
    j.agents.forEach(function (a) { ids[a.id] = 1; by[a.id] = a; row(a) })
    Object.keys(R).forEach(function (i) { if (!ids[i]) { R[i].box.remove(); delete R[i] } })
    var top = j.tree.map(function (s) {
      var S = group(s, 0, seen), all = [], runs = s.groups.filter(function (x) { return x.run }).length
      var kids = s.groups.map(function (x) {
        var g = group(x, 1, seen), as = x.agents.map(function (i) { return by[i] }), mixed = as.some(function (a) { return a.kind !== (x.run ? as[0].kind : x.name) })
        as.forEach(function (a) { var r = R[a.id]; put(r.who, x.run ? a.agent : who(a)); r.chip.hidden = !mixed; r.box.dataset.q = [x.name, x.run, s.name].join(' ') })
        put(g.cnt, count(as)); said(g, as); all = all.concat(as); g.kids = as.map(function (a) { return R[a.id].box })
        return g
      })
      put(S.cnt, (runs ? runs + (runs === 1 ? ' run · ' : ' runs · ') : '') + all.length + (all.length === 1 ? ' agent' : ' agents')); said(S, all); S.kids = kids.map(function (g) { return g.box })
      kids.concat(S).forEach(function (g) { fill(g.box, g.kids, g.box.firstChild) })
      return S.box
    })
    Object.keys(G).forEach(function (i) { if (!seen[i]) { G[i].box.remove(); delete G[i] } })
    fill(list, top)
    if (at && at !== d.activeElement && list.contains(at)) at.focus({ preventScroll: true })   // a moved row loses it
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
    clocks(); sift()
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
  d.addEventListener('input', X.sift = function (x) { if (x.target.id === 'q') sift() })
  X.off = function () { stop = true; d.removeEventListener('input', X.sift); clearTimeout(tm); clearInterval(ck); d.removeEventListener('visibilitychange', X.vis) }
  if (X.j) show(X.j)
  ck = setInterval(function () { if (!d.hidden) clocks() }, 1000)
  poll()
})()
