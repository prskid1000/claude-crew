"""Dash tabs: the dashboard's five tabs (owner 2026-12-28): which section is in which tab, the sections it draws itself (Needs action, Running
now, Time line, Just finished) and the tabs' CSS / JS. The page loads and draws the open tab only; the others load when they are opened.
- Address: #now, #runs, #machine, #performance, #settings; #sec-<section> opens its tab. Keys 1 to 5. The last tab is remembered.
- Times count in the page (.ago, .lft, bars with data-a / data-b): a part's file changes only when its facts do.
Usage: imported by dash_page (format_supervise_html); no CLI of its own. Exit codes: none (library).
Sections: L23-24 _wf · L27-30 _split · L33-37 _kind · L40-44 _plan_usual · L47-49 _step · L52-59 _agents · L62-93 needs ·
  L96-102 _left · L105-147 running · L150-152 _span · L155-196 time_line · L199-211 finished · L215-217 nav · L220-222 panels ·
  L225-226 files · L229-234 pick_js
"""
import datetime, os, re
import os.path as osp

from _kit import jsonio, paths

# (tab, name, its sections top to bottom); screens is drawn by lib/screens.js, it has no file. kitbag_serve.py SECTIONS lists the files.
TABS = (('now', 'Now', ('flags', 'screens', 'now')), ('runs', 'Runs', ('timeline', 'done', 'runs', 'holds')), ('machine', 'Machine', ('machine',)),
        ('performance', 'Performance', ('trends',)), ('settings', 'Settings', ('settings',)))
LANE_HOURS = 3
LANES, ROWS, DONE = 12, 4, 12   # runs in the time line, bars above each other in one, rows of Just finished


# ---- parts
def _wf(a):
    return '(workflow)' in str(a.get('name') or '')


def _split(a):
    """(name, role) of a report agent: 'devy-B-tour (devy)'."""
    m = re.match(r'^(.*?)\s*\(([^)]*)\)\s*$', str(a.get('name') or ''))
    return (m.group(1), m.group(2)) if m else (str(a.get('name') or ''), '')


def _kind(run, role=''):
    for rx, v in (('^(testy|qa)|^checky', 'Test'), ('^(bugfix|buildy)|^devy', 'Build'), ('^kitty', 'Kit'), ('^(deploy|opsy)', 'Deploy'), ('^revy', 'Review')):
        if re.search(rx, role) or not role and re.search(rx, run):
            return v
    return 'Agent'


def _plan_usual(run, code):
    """The usual minutes of a tester's part, when its plan rests on history; else None (said as "no usual time yet")."""
    p = jsonio.read_json(osp.join(paths.kit_path('work'), 'qa-runs', str(run), 'plan.json')) if run and code else None
    t = next((t for t in (p or {}).get('tasks') or [] if t.get('code') == code), None) if isinstance(p, dict) else None
    return float(t['p50']) if t and t.get('p50') and 'history' in str(t.get('basis') or '') else None


def _step(a):
    s = re.sub(r'^(?:Test|Verify|Review|Fix|Build|Decide|Deploy) · ', '', str(a.get('doing') or a.get('task') or ''))
    return re.sub(r'\b(?:Bash|PowerShell): ', '', s)


def _agents(j):
    """The report's agents, brought up to the board of now: without those that left it, with those that joined since."""
    out = [a for a in j.get('agents') or [] if a and not (a.get('state') == 'ACTIVE' and a.get('session') in (j.get('boardLeft') or []))]
    have = {_split(a)[0] for a in out if a.get('state') == 'ACTIVE'}
    for b in j.get('boardLive') or []:
        if b and b.get('agent') not in have:
            out.append({'name': f"{b['agent']} ({b.get('type') or ''})", 'area': b.get('area'), 'run': b.get('run'), 'started': b.get('joined'), 'last': b.get('beat'), 'state': 'ACTIVE'})
    return out


def needs(h, flags, fixed, notes, history):
    """Needs action: a plain sentence and the next step per flag, the flag's own text unfolded; the watched ones and the notes folded."""
    from bossy.lib import flag_words, supervise_report as sr
    e = h.e
    text = lambda f: str(sr.flag_cells(f, True).get('problem') or f.get('what') or '')

    def row(g):
        f0 = g[0]
        c = sr.flag_cells(f0, True)
        lv = str(f0.get('level'))
        s, nxt, _ = flag_words.plain(f0)
        who = ', '.join(dict.fromkeys(w.strip() for x in g for w in str(sr.flag_cells(x, True).get('who') or '').split(','))).strip(', ')
        n = f" <span class=fxn title='seen {len(g)} times this round'>x{len(g)}</span>" if len(g) > 1 else ''
        noun = str(f0.get('group') or '').strip()
        if noun and len(g) > 1:   # one watch over many tasks: its own noun with the count
            s, n = f'{len(g)} {noun}', ''
        raw = ''.join(f'<li>{e(x)}</li>' for x in dict.fromkeys(x for f in g for x in re.split(r' / (?=[A-Z])', text(f))))
        ask = bool(re.match(r'^DECISION (?!.*FYI)', str(f0.get('what') or '')))
        do = '' if ask else f"<p class=m>{e(c.get('action'))}</p>"   # a question's own action text is the coordinator's
        age = h.min_ago(c.get('age')) if str(c.get('age') or '').strip() else ''
        return (ask, lv, f"<details class='nf f {lv}'{' open' if ask else ''}><summary><span class='chip lv {lv}'>{'Needs action' if lv == 'ACT' else 'To know'}</span><span class=w>{e(s)}{n}</span>"
                f"<span class=hp>{e(nxt)}</span><span class=ag>{age}</span></summary><div class=nfx><ul>{raw}</ul><p class=m><b>{e(c.get('kind'))}</b>{f' · {e(who)}' if who else ''}</p>{do}</div></details>")
    rows = [row(g) for g in sr.flag_groups(flags)]
    act = [r for r in rows if r[1] == 'ACT']
    watch = [r[2] for r in rows if r[1] == 'WATCH']
    small = '' if any(r[0] for r in act) or not act else '<p class="m nq">No question waits for you.</p>'
    top = ''.join(r[2] for r in sorted(act, key=lambda r: not r[0])) or '<p class=empty>Nothing needs action.</p>'
    note = lambda w, k='': f"<li class=f title='{e(re.sub('^auto-fixed: *', '', w, flags=re.I))}'>{k}{e(flag_words.plain({'what': w})[0])}</li>"
    known = [note(str(f.get('what') or ''), '<span class="chip fxd">Fixed</span> ') for f in fixed] + [note(n) for n in notes]
    more = [('fl-know', f'{len(watch)} to know', ''.join(watch)) if watch else None,
            ('fl-note', f"{len(known)} {'note' if len(known) == 1 else 'notes'}", f"<ul class='info nni'>{''.join(known)}</ul>") if known else None]
    return small + top + ''.join(f"<details class='sec sub nfm' id=sec-{i}><summary><h3>{t}</h3></summary><div class=bd>{b}</div></details>" for i, t, b in filter(None, more)) + f'<div id=fl-hist hidden>{history}</div>'


def _left(h, start, usual):
    """The bar and the words of the time left: the page counts them; without a usual time it says so."""
    if not usual or not start:
        return "<span class='mt no'></span>", '<span class=m>no usual time yet</span>'
    from bossy.lib import supervise_stats as ss
    a, b = ss.iso_o(start), ss.iso_o(start + datetime.timedelta(minutes=usual))
    return f"<span class=mt><i data-a='{a}' data-b='{b}'></i></span>", f"<span class=lft data-t='{b}' data-u='{round(usual)}'></span>"


def running(h, j):
    """Running now: (count words, html): a head per run with its steps, a row per agent with its step, time so far and time left."""
    from bossy.lib import supervise_stats as ss
    e = h.e
    act = [a for a in _agents(j) if a.get('state') == 'ACTIVE']
    runs = {}
    for a in act:
        r = runs.setdefault(str(a.get('run') or _split(a)[0]), [None, []])
        if _wf(a):
            r[0] = a
        else:
            r[1].append(a)
    n = sum(len(k) for _, k in runs.values())
    if not runs:
        return '', '<p class=empty>No agent is running.</p>'
    ago = lambda t: f"<span class=ago data-t='{ss.iso_o(t)}'></span>" if t else ''

    kind = lambda name, kids: next((k for k in [_kind(name)] + [_kind('', _split(a)[1]) for a in kids] if k != 'Agent'), 'Agent')   # by the run's name, else its first agent's role

    def agent(a, run, alone):
        nm, role = _split(a)
        area = str(a.get('area') or '')
        t = ss.dt(a.get('started') or a.get('since'))
        bar, left = _left(h, t, _plan_usual(run, area))
        small = ' · '.join(x for x in (role, area if area not in ('kit', '') else '') if x)
        wait = f"waits: {re.sub('^waiting: ', '', str(a['wait']))}" if a.get('wait') else ''
        return (f"<div class='nr f{'' if alone else ' sub'}'><span class=nn>{f'<span class=chip>{_kind(run, role)}</span>' if alone else ''}<b translate=no>{e(nm)}</b> <small translate=no>{e(small)}</small></span>"
                f"<span class=ns title='{e(' · '.join(x for x in (str(a.get('doing') or ''), wait) if x))}'>{e(_step(a))}</span><span class=nt>{ago(t)}</span>{bar}<span class=nl>{left}</span></div>")

    def run(name, w, kids):
        head = ''
        if w:
            m = re.search(r'steps (\d+)/(\d+)', str(w.get('task') or ''))
            d, k = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            seg = ''.join(f"<i class={'on' if i < d else 'now' if i < d + int(w.get('left') or 0) else 'to'}></i>" for i in range(min(k, 60)))
            does = ', '.join(x for x in (re.sub(' · .*', '', str(w.get('doing') or '')), re.sub('^next: ', 'then ', str(w.get('next') or ''))) if x)
            head = (f"<div class='nr f'><span class=nn><span class=chip>{kind(name, kids)}</span><b translate=no>{e(name)}</b></span><span class=ns>{e(does)}</span><span class=nt>{ago(ss.dt(w.get('started')))}</span>"
                    f"<span class=stp title='{d} of {k} steps'>{seg}</span><span class=nl>{d} of {k} steps</span></div>")
        elif len(kids) > 1:
            head = f"<div class='nr f'><span class=nn><span class=chip>{kind(name, kids)}</span><b translate=no>{e(name)}</b></span></div>"
        return f"<div class=ng>{head}{''.join(agent(a, name, not head) for a in sorted(kids, key=lambda a: str(a.get('started') or '')))}</div>"
    order = sorted(runs.items(), key=lambda x: (x[1][0] is None, x[0]))
    return f"{n} {'agent' if n == 1 else 'agents'} in {len(runs)} {'run' if len(runs) == 1 else 'runs'}", ''.join(run(r, w, k) for r, (w, k) in order)


def _span(a, b):
    m = max(0, int((b - a).total_seconds() // 60))
    return 'under 1 min' if m < 1 else f'{m} min' if m < 60 else f'{m // 60} h {m % 60} min'


def time_line(h, j):
    """The last hours, a lane per run: ended bars stand, running ones and the now line grow in the page."""
    from bossy.lib import supervise_stats as ss
    e = h.e
    at = h.at.replace(minute=h.at.minute // 10 * 10, second=0, microsecond=0)
    t0, t1 = at - datetime.timedelta(hours=LANE_HOURS), at + datetime.timedelta(minutes=35)
    pos = lambda d: 100 * (d - t0).total_seconds() / (t1 - t0).total_seconds()
    lanes = {}
    for a in _agents(j):
        live = a.get('state') == 'ACTIVE'
        s, n = ss.dt(a.get('started')), None if live else ss.dt(a.get('ended') or a.get('last'))
        if s and (live or n and n > t0):
            lanes.setdefault(str(a.get('run') or 'no run'), []).append((a, s, n))
    if not lanes:
        return '<p class=empty>Nothing ran in the last hours.</p>'

    def lane(run, xs):
        kids, rows = [x for x in xs if not _wf(x[0])] or xs, []
        for x in sorted(kids, key=lambda x: x[1]):
            k = next((i for i, v in enumerate(rows) if v[-1][2] and v[-1][2] <= x[1]), None)
            if k is None:
                rows.append([x])
            else:
                rows[k].append(x)
        bars = ''
        for i, v in enumerate(rows[:ROWS]):
            for a, s, n in v:
                nm, area = _split(a)[0], str(a.get('area') or '')
                lf, end = max(0.0, pos(s)), pos(n or at)
                bars += (f"<i class='jb {'bad' if a.get('stopped') else 'ok' if n else 'run'}' style='left:{lf:.1f}%;width:{max(.4, end - lf):.1f}%;top:{i * 19}px'"
                         f"{'' if n else f' data-l={lf:.1f}'} title='{e(nm)}{f' · {e(area)}' if area not in ('', 'kit') else ''}: {s.strftime('%H:%M')} to {n.strftime('%H:%M') + ', ' + _span(s, n) if n else 'now'}'>{e(area if area not in ('', 'kit') else nm) if end - lf > 5 else ''}</i>")
        more = f"<small>+{len(rows) - ROWS} more</small>" if len(rows) > ROWS else ''
        return f"<div class='ln f'><span class=nn title='{e(run)}' translate=no><b>{e(run)}</b>{more}</span><div class=lt1 style='height:{min(ROWS, len(rows)) * 19 - 2}px'>{bars}</div></div>"
    order = sorted(lanes.items(), key=lambda x: (all(n for _, _, n in x[1]), -max((n or t1).timestamp() for _, _, n in x[1])))
    tick, ticks = t0 + datetime.timedelta(minutes=(30 - t0.minute % 30) % 30), ''
    while tick < t1:
        if 6 < pos(tick) < 94:   # its text stays inside the box
            ticks += f"<small style='left:{pos(tick):.1f}%'>{tick.strftime('%H:%M')}</small>"
        tick += datetime.timedelta(minutes=30)
    rest = f"<p class=m>{len(order) - LANES} more {'run' if len(order) == LANES + 1 else 'runs'}: the table below</p>" if len(order) > LANES else ''
    return (f"<div class=tlx data-a='{ss.iso_o(t0)}' data-b='{ss.iso_o(t1)}'><div class=ln><span></span><div class=tk>{ticks}</div></div>{''.join(lane(*x) for x in order[:LANES])}"
            f"<div class=nowl><span></span><div><i style='left:{pos(at):.1f}%'></i></div></div></div>{rest}")


def finished(h, j):
    """Just finished: the newest ended agents and runs: name, run, how long, when."""
    from bossy.lib import supervise_stats as ss
    e = h.e
    xs = sorted(((ss.dt(a['ended']), a) for a in j.get('agents') or [] if a and a.get('state') in ('FINISHED', 'STOPPED', 'CRASHED') and ss.dt(a.get('ended'))), key=lambda x: x[0], reverse=True)
    out = []
    for n, a in xs[:DONE]:
        nm, role = _split(a)
        s, bad = ss.dt(a.get('started')), a.get('stopped') or a.get('state') != 'FINISHED'
        small = 'whole run' if _wf(a) else str(a.get('area') or '') if a.get('area') != 'kit' else role
        out.append(f"<div class='fr f'><span class='chip {'bad' if bad else 'ok'}'>{'Stopped' if bad else 'Finished'}</span><span class=nn title='{e(nm)}'><b translate=no>{e(nm)}</b> <small translate=no>{e(small)}</small></span>"
                   f"<span class=ns translate=no>{e(a.get('run') if not _wf(a) else a.get('done'))}</span><span class=nt>{'took ' + _span(s, n) if s else ''}</span><span class=ag title='{n.strftime('%Y-%m-%d')}'>{n.strftime('%H:%M')}</span></div>")
    return ''.join(out) or '<p class=empty>Nothing finished yet.</p>'


# ---- assets
def nav():
    """The tab links: name and its number key; the filter adds its hits in the other tabs (.nh)."""
    return "<nav class=tabs1 aria-label='Tabs'>" + ''.join(f"<a href=#{k} data-tab={k}>{n}<kbd title='key {i}'>{i}</kbd><span class=nh hidden></span></a>" for i, (k, n, _) in enumerate(TABS, 1)) + '</nav>'


def panels(part):
    """The layout of main: a panel per tab, its sections by part(name)."""
    return ''.join(f"<!--tab:{k}--><div class='tabp tab-{k}{'' if len(secs) > 1 else ' one'}' data-tabp={k}>{''.join(part(s) for s in secs)}</div><!--/tab-->" for k, _, secs in TABS)


def files(tab):
    return [s for k, _, secs in TABS if k == tab for s in secs if s != 'screens']


def pick_js():
    """Head script: the open tab (address, else the last one, else Now) and its sections' files."""
    m = {k: files(k) for k, _, _ in TABS}
    return ('window.KC_T=' + jsonio.compact(m) + ";window.kcTabOf=function(a){var h=(a||location.hash).slice(1),k,l=null;if(KC_T[h])return h;h=h.replace(/^sec-/,'');"
            "h={screens:'now',flagmap:'flags','fl-know':'flags','fl-note':'flags'}[h]||h;for(k in KC_T)if(KC_T[k].indexOf(h)>=0)return k;"
            "try{l=localStorage.getItem('kc-tab')}catch(e){}return KC_T[l]?l:'now'};window.KC_TAB=kcTabOf();document.documentElement.dataset.tab=KC_TAB;")


TABS_CSS = (
    '.tabs1{display:flex;gap:4px;align-items:center;min-width:0}.tabs1 a{display:inline-flex;gap:7px;align-items:baseline;padding:5px 12px;border-radius:8px;font-size:13px;font-weight:600;color:var(--mt);text-decoration:none;'
    'white-space:nowrap}.tabs1 a:hover{color:var(--fg)}.tabs1 a[aria-current]{background:color-mix(in srgb,var(--sage) 17%,transparent);color:var(--fg)}.tabs1 a:focus-visible,.nf>summary:focus-visible{outline:2px solid var(--sage);outline-offset:-2px}'
    '.tabs1 kbd{font:inherit;font-size:11px;color:var(--mt);font-weight:500}.nh{font-size:11px;font-weight:600;padding:0 6px;border-radius:999px;background:var(--sf2);color:var(--fg)}'
    '.tabp{display:none}details.sec{scroll-margin-top:52px}' + ''.join(f'[data-tab={k}] .tab-{k}{{display:block}}' for k, _, _ in TABS) +
    '[data-tab=runs] .tab-runs{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(0,1fr);gap:0 10px;align-items:stretch}.tab-runs>:not(#sec-timeline,#sec-done){grid-column:1/-1}.wrap{max-width:none;padding:2px 16px 24px}'
    '.tabp>details.top>summary h2{font-size:14px;text-transform:none;letter-spacing:0}.allb{display:flex;justify-content:flex-end;gap:8px;margin:8px 0 -2px}:is([data-tab=now],[data-tab=settings]) .allb{display:none}.allb .ga{margin:0;min-height:28px}'
    'header.top .chip{min-height:22px;text-decoration:none}header.top .tb{align-items:center}.ldg main{opacity:.55}.one>details.top>summary{cursor:default}'
    '.nf{border-top:1px solid var(--ln)}.nf:first-of-type{border-top:0}.nf>summary{display:grid;grid-template-columns:104px minmax(0,1.25fr) minmax(0,1fr) 96px;gap:12px;padding:5px 0;min-height:30px;font-size:13px}.nf>summary::after{display:none}'
    '.nf>summary:hover{background:color-mix(in srgb,var(--sf2) 55%,transparent)}.nf .chip.lv{justify-self:start;margin:0}.ns{min-width:0;overflow-wrap:anywhere}.nf:not([open]) :is(.w,.hp){overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}.nf .hp,.ag{color:var(--mt)}'
    '.ag{text-align:right;font-size:12px;font-variant-numeric:tabular-nums;white-space:nowrap}.ag .tm{display:none}.nfx{margin:0 0 8px 116px;font-size:12.5px;overflow-wrap:anywhere}.nfx ul{margin:0 0 4px;padding-left:16px}.nfx p{margin:2px 0}.nfm .bd{padding-top:2px}.nq{margin:0 0 4px}'
    '.nr{display:grid;grid-template-columns:minmax(180px,300px) minmax(0,1fr) 78px minmax(90px,220px) 200px;gap:12px;align-items:center;padding:4px 0;font-size:13px}.ng{border-top:1px solid var(--ln);padding:3px 0}.ng:first-of-type{border:0}'
    '.nn{min-width:0;overflow-wrap:anywhere}.nn b{font-weight:620}.nn .chip{margin-right:8px;min-width:52px}.nn small,.nl,.nt,.fr .ns{color:var(--mt);font-size:12.5px}.nr.sub>.nn{padding-left:12px}'
    '.nt{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.nl{white-space:nowrap;font-variant-numeric:tabular-nums}.nl b{color:var(--fg)}'
    '.mt{display:block;height:6px;border-radius:3px;background:var(--sf2);overflow:hidden}.mt i{display:block;height:100%;width:0;background:var(--sage)}.mt i.over{background:var(--watch)}.mt.no{background:repeating-linear-gradient(90deg,var(--sf2) 0 5px,transparent 5px 9px)}'
    '.stp{display:flex;gap:1px;height:9px}.stp i{flex:1;background:var(--sf2);border-radius:1px}.stp i.on{background:var(--sage)}.stp i.now{background:var(--sage2)}'
    '.tlx{position:relative}.ln{display:grid;grid-template-columns:190px minmax(0,1fr);gap:12px;margin:0 0 5px;font-size:12.5px}.ln small{color:var(--mt);margin-left:6px}.lt1{position:relative;background:color-mix(in srgb,var(--sf2) 55%,transparent);border-radius:4px;overflow:hidden}'
    '.tk{position:relative;height:15px}.tk small{position:absolute;transform:translateX(-50%);font-size:11px;margin:0}.jb{position:absolute;height:17px;border-radius:3px;font-style:normal;font-size:10.5px;line-height:17px;padding:0 5px;overflow:hidden;'
    'white-space:nowrap;text-overflow:ellipsis;color:var(--fg);background:color-mix(in srgb,var(--slate) 45%,var(--sf));min-width:3px}.jb:empty{padding:0}.jb.run{background:color-mix(in srgb,var(--sage) 50%,var(--sf))}.jb.bad{background:color-mix(in srgb,var(--act) 45%,var(--sf))}'
    '.nowl{position:absolute;inset:15px 0 0;display:grid;grid-template-columns:190px minmax(0,1fr);gap:12px;pointer-events:none}.nowl div{position:relative}.nowl i{position:absolute;top:0;bottom:0;width:2px;background:var(--fg)}'
    '.fr{display:grid;grid-template-columns:82px minmax(0,1.2fr) minmax(0,1fr) 104px 44px;gap:10px;align-items:center;padding:4px 0;border-top:1px solid var(--ln);font-size:13px}.fr:first-of-type{border:0}.fr>.chip{justify-self:start}'
    '@media(max-width:1149px){.tab-runs>*{grid-column:1/-1!important}.nr{grid-template-columns:minmax(150px,220px) minmax(0,1fr) 72px 110px 140px}}'
    '@media(max-width:1339px){.tabs1{order:9;width:100%;overflow-x:auto}}'
    '@media(max-width:699px){.wrap{padding:0 8px 24px}header.top{padding:6px 8px;gap:6px 8px}.brand span,.tabs1 kbd,header.top .sp{display:none}.tabs1{justify-content:space-between;gap:0}.tabs1 a{padding:5px 8px;font-size:12.5px;gap:4px}.tb{flex:1;gap:6px;min-width:0;flex-wrap:wrap;justify-content:flex-end}header.top .tb input[type=search]{flex:1 1 90px;min-width:90px;width:90px}'
    '.nf>summary{grid-template-columns:minmax(0,1fr) auto;gap:3px 8px}.nf>summary .ag{order:2}.nf>summary :is(.w,.hp){grid-column:1/-1;order:3;white-space:normal}.nfx{margin-left:0}'
    '.nr{grid-template-columns:minmax(0,1fr) auto;gap:3px 10px}.nr .ns{grid-column:1/-1;order:5;white-space:normal}.nr .nl{order:4;text-align:right}.nr>:is(.mt,.stp){order:3}.nr.sub>.nn{padding-left:0}.ln,.nowl{grid-template-columns:92px minmax(0,1fr);gap:8px}'
    '.fr{grid-template-columns:auto minmax(0,1fr) auto}.fr :is(.ns,.nt){display:none}}')


# The page script: which tab is open, going to another one, the keys, the filter's hits in the other tabs, the counting times.
TABS_JS = r"""(function(){var d=document,L=localStorage,S=sessionStorage,q=d.getElementById('q');
function mark(){d.querySelectorAll('.tabs1 a').forEach(function(a){if(a.dataset.tab==KC_TAB)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')})}
function at(h){if(!/^#sec-/.test(h))return;var s=d.querySelector(h);if(!s)return;for(var p=s;p;p=p.parentElement&&p.parentElement.closest('details'))p.open=true;s.scrollIntoView();history.replaceState(null,'','#'+KC_TAB)}   // the plain address: a refresh does not go back to the section
window.kcTab=function(t,h){if(!KC_T[t])return;h=h||'#'+t;var old=KC_TAB;if(location.hash!=h)history.pushState(null,'',h);if(t==old)return at(h);
 S.setItem('kc-y-'+old,scrollY);var dr=d.querySelector('[data-tabp]');if(dr&&!d.querySelector('[data-tabp='+old+']'))old=dr.dataset.tabp;KC_TAB=t;d.documentElement.dataset.tab=t;try{L.setItem('kc-tab',t)}catch(e){}mark();
 if(d.querySelector('[data-tabp='+t+']')){scrollTo(0,+S.getItem('kc-y-'+t)||0);dispatchEvent(new Event('resize'));at(h);return}   // a page with every tab in it (kitbag.py ui-check)
 if(/^#sec-/.test(h))S.setItem('kc-go',h);d.documentElement.classList.add('ldg');
 if(window.kcSwap)kcSwap(1).catch(function(){d.documentElement.classList.remove('ldg');KC_TAB=old;d.documentElement.dataset.tab=old;history.replaceState(null,'','#'+old);mark()})};   // no server: the tab stays
function back(){var t=kcTabOf();if(t!=KC_TAB)kcTab(t,location.hash||'#'+t);else at(location.hash)}
addEventListener('popstate',back);
d.addEventListener('click',function(x){var a=x.target.closest('a[href^="#"]');if(!a||x.ctrlKey||x.metaKey||x.shiftKey)return;var h=a.getAttribute('href'),t=a.dataset.tab;x.preventDefault();kcTab(t||kcTabOf(h),h)});
d.addEventListener('keydown',function(x){if(x.ctrlKey||x.metaKey||x.altKey||d.querySelector('dialog[open]')||x.target.closest&&x.target.closest('input,textarea,select,[contenteditable]'))return;
 var k=Object.keys(KC_T)[+x.key-1];if(x.key>='1'&&x.key<='9'&&k){x.preventDefault();kcTab(k)}});
// the filter's hits in the tabs that are not drawn: their files are read once per word typed, nothing of them is drawn
var F={},run=0;
function sec(n){return F[n]||(F[n]=fetch('/supervise-data/'+n+'.js',{cache:'no-cache'}).then(function(r){return r.ok?r.text():''}).then(function(t){return t?JSON.parse('['+t.slice(t.indexOf('(')+1,t.lastIndexOf(')'))+']'):[]},function(){F[n]=0;return []}))}
function text(h,t){return new DOMParser().parseFromString(KC_EX([h,t]),'text/html')}
function hits(x,v){var n=0;x.querySelectorAll('.f').forEach(function(e){if(e.textContent.toLowerCase().indexOf(v)>=0)n++});return n}
function count(n,v){var seen={},add=function(p,y){return p+y};   // folded groups hold folded groups: each file once, to the last level
 function one(x){var c=hits(x,v),k=[];x.querySelectorAll('[data-lz]').forEach(function(g){var f=n+'-lz-'+g.getAttribute('data-lz');if(!seen[f]){seen[f]=1;k.push(f)}});
  return Promise.all(k.map(function(f){return sec(f).then(function(z){var b=z[1]||{};return Promise.all(Object.keys(b).map(function(g){return one(text(b[g],z[2]))})).then(function(r){return r.reduce(add,0)})})})).then(function(r){return r.reduce(add,c)})}
 return sec(n).then(function(a){return a[1]?one(text(a[1],a[2])):0})}
function other(){var v=(q.value||'').trim().toLowerCase(),me=++run;d.querySelectorAll('.tabs1 a').forEach(function(a){var b=a.querySelector('.nh'),t=a.dataset.tab;b.hidden=true;if(v.length<2||d.querySelector('[data-tabp='+t+']'))return;
 Promise.all(KC_T[t].map(function(n){return count(n,v)})).then(function(r){if(me!=run)return;var c=r.reduce(function(p,y){return p+y},0);b.textContent=c;b.title=c+(c==1?' hit':' hits')+' for the filter in this tab';b.hidden=!c;
  var m=d.getElementById('nm');if(c&&m&&!m.hidden)m.textContent='No match in this tab. The numbers beside the tabs show where it is.'})})}
var tm;q.addEventListener('input',function(){clearTimeout(tm);var m=d.getElementById('nm');if(m)m.textContent='No match.';tm=setTimeout(other,350)});if(q.value)other();
// times that count in the page
function span(m){return m<60?m+' min':Math.floor(m/60)+' h '+m%60+' min'}
window.kcCount=function(){var w=Date.now();d.querySelectorAll('.lft').forEach(function(e){var m=Math.round((new Date(e.dataset.t)-w)/6e4),t=m>0?'about '+span(m)+' left':span(-m)+' over the usual '+span(+e.dataset.u);if(e.textContent!=t)e.textContent=t});
 d.querySelectorAll('.mt i[data-a]').forEach(function(e){var a=+new Date(e.dataset.a),p=100*(w-a)/(new Date(e.dataset.b)-a);e.style.width=Math.min(100,Math.max(0,p)).toFixed(1)+'%';e.classList.toggle('over',p>=100)});
 d.querySelectorAll('.tlx').forEach(function(x){var a=+new Date(x.dataset.a),p=Math.min(100,100*(w-a)/(new Date(x.dataset.b)-a));x.querySelectorAll('.jb[data-l]').forEach(function(b){b.style.width=Math.max(.4,p-b.dataset.l).toFixed(2)+'%'});x.querySelector('.nowl i').style.left=p.toFixed(2)+'%'})};
kcCount();setInterval(kcCount,1e4);mark();try{L.setItem('kc-tab',KC_TAB)}catch(e){}var go=S.getItem('kc-go');S.removeItem('kc-go');if(go||KC_Y==null)at(go||location.hash)})();"""
