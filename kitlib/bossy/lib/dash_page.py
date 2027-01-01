"""Dash page: the supervise dashboard's HTML: page helpers, the page and its section parts (format_supervise_html), the Settings
band, the Performance band (format_delivery_html), their day rows and the page CSS / JS (byte-equal pages).
Moved from supervise_resources.py (data: write_supervise_html) and outcomes.py; both re-export the names.
Usage: imported by dash_live (write_dash_files); no CLI of its own. Exit codes: none (library).
Sections: L17-49 rows · L52-740 page · L743-943 delivery · L946-1314 page assets
"""
import datetime, glob, json, os, re
import os.path as osp

from _kit import config, fmt, jsonio, leases, paths
from _kit.config import uniq as _uniq
from _kit.fmt import value_text as _s
from _kit.jsonio import read_json as _read
from bossy.lib.outcomes import OUTCOME_BUCKETS, _at, _fl, _int, _list, perf_day_rows


# ---- rows: Trends day rows only the page reads (signals per day, coordinator hours) and the run pages on disk
def signals_per_day(dates):
    """Lesson signals recorded per day (bossy.py learn; retired ones not counted): Kit health's second total per day."""
    from bossy.lib import supervise_stats
    try:
        from bossy.lib import learn
        n = {}
        for s in learn._signals(paths.kit_path('signals')):
            t = supervise_stats.dt(s.get('at')) if s.get('kind') != 'retired' else None
            if t:
                n[t.strftime('%Y-%m-%d')] = n.get(t.strftime('%Y-%m-%d'), 0) + 1
        return [float(n.get(d, 0)) for d in dates]
    except Exception:
        return [None] * len(dates)


def coord_day_row(hx, dates):
    """Trends > Usage: the owner's coordinator and interactive sessions' active hours per day (session_history; owner 2026-12-05: the
    one day heatmap holds it, Sessions keeps only the supervising session + shells)."""
    from bossy.lib import supervise_stats as ss
    top = [s for s in _l((hx or {}).get('sessions')) if s and not s.get('hidden') and s.get('kind', 'interactive') in ('coordinator', 'interactive')]
    if not top:
        return []
    v = [sum(ss.num((_l((s.get('days') or {}).get(d)) or [0])[0]) for s in top) / 60 or None for d in dates]   # a day: [active min, tokens, turns]
    t = sum(x for x in v if x)
    return [{'n': 'Coordinator h', 'mk': 'coordinator-hours-day', 'd': dates, 'v': v, 'fmt': ss.n1, 't': ss.n1(t) if t else '—', 'quiet': True,
             'title': f"hours the owner's {len(top)} coordinator and interactive sessions were active that day; 7 d: sum"}]


def _run_pages():
    """The run step pages on disk (a section-only render has no usage pass: dash_live.write_dash_files keeps them)."""
    d = osp.join(osp.dirname(paths.kit_path('supervise-report')), 'supervise-runs')
    return {f[:-5] for f in os.listdir(d) if f.endswith('.html')} if osp.isdir(d) else set()


# ---- page: helpers h, the page and its section parts, the Settings band, folds
class PageHelpers(dict):
    """Page helper container supporting both dict indexing and attribute lookup."""
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None


def page_helpers(j, only=()):
    """Build template/card formatting helpers (`e`, `n1`, `at`, `when`, `fold`, `section`, `table`, etc.) bound to sweep data `j`."""
    from bossy.lib import supervise_stats as ss
    e, n1, ps = ss.enc, ss.n1, ss.ps
    j = j or {}
    h = PageHelpers(j=j, st=j.get('stats') or {}, e=e, n1=n1, want=lambda n: not only or n in only)
    at = ss.dt(j.get('at')) or datetime.datetime.now()
    h['at'] = at

    def ago(x):
        t = ss.dt(x)
        if not t:
            return ''
        m = ss.rnd(max(0.0, (at - t).total_seconds() / 60))
        return 'now' if m < 1 else f'{m} min' if m < 60 else f'{m // 60} h {m % 60} min' if m < 1440 else f'{m // 1440} d'

    def when(x):
        t = ss.dt(x)
        if not t:
            return '<span class=m>—</span>'
        return (f"<span class=tm>{t.strftime('%H:%M' if t.date() == at.date() else '%m-%d %H:%M')} · </span>"
                f"<span class=ago data-t='{ss.iso_o(t)}' title='{t.strftime('%Y-%m-%d %H:%M')}'>{ago(x)}</span>")   # .ago: the page JS recounts it live

    def min_ago(v):
        m = re.match(r'^\s*(\d+(?:\.\d+)?)(?: min)?\s*$', ps(v), re.I)
        return when(at - datetime.timedelta(minutes=float(m.group(1)))) if m else e(v)

    def st_cls(s):
        s = ps(s)
        return 's-stuck' if re.search('STUCK', s, re.I) else 's-act' if re.match('^ACTIVE', s, re.I) else 's-fin' if re.match('^FINISHED', s, re.I) else 's-oth'

    def bar(v, mx, label, tone=''):
        v, mx = ss.num(v), ss.num(mx)
        if mx <= 0:
            return ''
        pc = min(100.0, 100 * v / mx)
        bc = tone or ('act' if pc >= 100 else 'watch' if pc >= 80 else 'sage')
        return f"<span class=bar><i class={bc} style='width:{n1(pc)}%'></i></span><span class=bl>{e(label)}</span>"

    def fold(id_, title, count, inner='', open=False, tag='h3', cls='', extra=''):
        none = not isinstance(count, dict) and ps(count) == '0'
        cnt = f"<span class=cnt>({count['h'] if isinstance(count, dict) else e(count)})</span>" if isinstance(count, dict) or ps(count) != '' else ''
        return (f"<details class='sec {cls}{' none' if none else ''}' id=sec-{id_}{' open' if open and not none else ''}><summary><{tag}>{e(title)}</{tag}>{cnt}{extra}</summary>"
                f"{'' if none else f'<div class=bd>{inner}</div>'}</details>")

    def section(id_, title, count, inner, open=False, extra=''):
        inner, tail = merge_folds(ps(inner))
        return fold(id_, title, count, inner, open=open, tag='h2', cls='top', extra=tail + extra)

    def table(cols, rows):
        rs = list(rows or [])
        if not rs:
            return '<p class=empty>None</p>'
        lo = [ps(c).startswith('~') for c in cols]
        cn = [ps(c).lstrip('~') for c in cols]
        th = ''.join(f"<th{' class=lo' if lo[ci] else ''}>{e(cn[ci])}</th>" for ci in range(len(cn)))
        trs = []
        for ri, r in enumerate(rs):
            r = r if isinstance(r, (list, tuple)) else [r]
            tds = []
            for ci, cv in enumerate(r):
                dk = f"data-k='{e(cn[ci] if ci < len(cn) else '')}'{' class=lo' if ci < len(lo) and lo[ci] else ''}"
                tds.append(f"<td {dk}>{cv['h']}</td>" if isinstance(cv, dict) else f"<td {dk}>{re.sub(r'([|/\\])', r'\1<wbr>', e(cv))}</td>")
            trs.append(f"<tr class={chr(39) + 'f more' + chr(39) if ri >= 10 else 'f'}>{''.join(tds)}</tr>")
        more = f"<button type=button class=sa data-n={len(rs)}>Show all ({len(rs)})</button>" if len(rs) > 10 else ''
        return f"<div class=tw><table><tr>{th}</tr>{''.join(trs)}</table>{more}</div>"   # <wbr>: keys and paths break at | / \

    def grid(cls, mn, items, mx=0, tag='div'):
        mas = '' if re.search(r'\bmach\b', cls) else f" data-mas{' data-fill' if re.search(r'\b(stats|res)\b', cls) else ''}"
        return f"<{tag} class='cg {cls}' style='--cmin:{mn}{f';--cmax:{mx}' if mx else ''}'{mas}>{''.join(x for x in items or [] if x)}</{tag}>"
    memo = {}

    def lnk(lk):
        return f"<a class=xl href='{e(lk.get('url'))}' target=_blank rel=noopener>{e(lk.get('text'))}</a>" if lk.get('url') else f"<span class=xl>{e(lk.get('text'))}</span>"

    def task_a(i):
        from _kit import host
        k = f't|{i}'
        if k not in memo:
            memo[k] = lnk(host.task_link(i))
        return memo[k]

    def mr_a(ref):
        from _kit import host
        k = f'm|{ref}'
        if k not in memo:
            memo[k] = lnk(host.mr_link(ref))
        return memo[k]

    def icv(ico, label, v, unit=''):
        return f"<span class='iv{' z' if re.match(r'^[0—]$', ps(v)) else ''}'>{ss.format_icon(ico, label)}{ps(v)}{f'<small>{unit}</small>' if unit else ''}</span>"

    def item(name, sub, inner='', tail=''):
        return f"<div class='ci f' title='{e(f'{name} · {sub}')}'><div class=tn>{e(name)}{tail}</div><div class=sm>{e(sub)}</div>{inner}</div>"
    nxt = re.search(r'(\d+(?:\.\d+)?)', ps(j.get('next')))
    h['next_min'] = float(nxt.group(1)) if nxt else 15.0
    h['hb_min'] = leases.sweep_minutes()

    def is_fin(a):   # stopped / crashed with no progress for one heartbeat: finished
        s = ps(a.get('state'))
        if s == 'FINISHED':
            return True
        if not re.match('^(STOPPED|CRASHED)', s, re.I):
            return False
        lt = ss.dt(a.get('last') or a.get('since'))
        return bool(lt) and (at - lt).total_seconds() / 60 > h['hb_min']

    def brief(t):   # a flag over 25 words: a one-line summary
        s = re.sub(r'(?:[A-Za-z]:)?(?:[^\s:()]*[\\/]){2,}([^\s\\/:()]+)', r'\1', re.sub(r'\([^()]{40,}\)', '(…)', t))
        wd = [w for w in re.split(r'\s+', s) if w]
        return ' '.join(wd[:25]) + ' …' if len(wd) > 25 else s

    def long(t):
        t = ps(t)
        if len([w for w in re.split(r'\s+', t) if w]) <= 25:
            return e(t)
        return f"<details class=lx><summary>{e(brief(t))}</summary><div class=lf>{e(t)}</div></details>"
    h.update(ago=ago, when=when, min_ago=min_ago, st_cls=st_cls, bar=bar, fold=fold, section=section, table=table, grid=grid, task_a=task_a, mr_a=mr_a,
             icv=icv, item=item, is_fin=is_fin, brief=brief, long=long, day_key=lambda back: (at - datetime.timedelta(days=back)).strftime('%Y-%m-%d'))
    from bossy.lib import usage as us   # format_delivery_html reads these four (the ps1 took them by dynamic scope)
    h.update(tiles=ss.tiles, day_heat=ss.day_heat, legend=us.legend, split_legend=us.split_legend)
    return h


def _l(v):
    """@($v) minus nulls."""
    return [x for x in (v if isinstance(v, (list, tuple)) else [v]) if x not in (None, '')]


def _sx_call(fn, x):
    try:
        return fn(x)
    except Exception:
        return None


def format_supervise_html(j, pages=None, parts=False, only=()):
    """Format the supervise dashboard HTML page or section parts dict `{shell, secs, names}`."""
    import urllib.parse
    from bossy.lib import supervise_stats as ss
    from bossy.lib import usage as us
    from bossy.lib import dash_live as dl
    from bossy.lib import dash_tabs as tabs
    h = page_helpers(j, only)
    j, st, e, n1, ps, at, want = h.j, h.st, h.e, h.n1, ss.ps, h.at, h.want
    when, fold, section, task_a = h.when, h.fold, h.section, h.task_a
    num, rnd, dt = ss.num, ss.rnd, ss.dt
    # L730-753: agents (one agent = one row: a QA run's board row joins its live workflow), counts, memory, disks
    agents = _l(j.get('agents'))
    flags = _l(j.get('flags'))
    qa_of = {}
    for w in ss._uniq([ps(a.get('run')) for a in agents if re.search(r'\(workflow\)$', ps(a.get('name')), re.I) and ps(a.get('run'))]):
        rds = []
        for lf in glob.glob(osp.join(glob.escape(paths.kit_path('launches')), f'self-*{w}*.json')):
            lr = _read(lf)
            if lr and ps(lr.get('run')) == w and ps(lr.get('runDir')):
                rds.append(osp.basename(ps(lr['runDir']).rstrip('\\/')))
        rds = ss._uniq(rds)
        if len(rds) == 1:
            qa_of[rds[0]] = w
    if qa_of:
        have = {f"{ps(a.get('run'))}|{ps(a.get('name'))}" for a in agents if ps(a.get('run')) not in qa_of}
        ag2 = []
        for a in agents:
            if ps(a.get('run')) not in qa_of:
                ag2.append(a)
                continue
            w = qa_of[ps(a.get('run'))]
            if f"{w}|{ps(a.get('name'))}" not in have:
                ag2.append(dict(a, run=w))
        agents = ag2
    from bossy.lib import supervise_report as srep
    n_act = len(srep.flag_groups(flags, ('ACT',)))   # a group = one watch
    next_min = h.next_min
    mt = re.search(r'\((.+)\)\s*$', ps(j.get('next')))
    nx_tail = f' · {mt.group(1)}' if mt else ''
    due_min = next_min
    os_next = dt(j.get('osNext'))
    if os_next:
        due_min = round((os_next - at).total_seconds() / 60, 1)
        nx_tail = f' · OS timer{nx_tail}'
    mem = j.get('mem') or {}
    tot, avail = num(mem.get('TotalGB')), num(mem.get('AvailGB'))
    used = tot - avail
    disk_lv = {}
    for f in flags:
        if ps(f.get('level')).upper() in ('ACT', 'WATCH'):
            md = re.match(r'^disk (\S+?):', ps(f.get('what')), re.I)
            if md and disk_lv.get(md.group(1)) != 'ACT':
                disk_lv[md.group(1)] = f.get('level')
    lv_rank = lambda dv: {'ACT': 0, 'WATCH': 1}.get(ps(disk_lv.get(ps(dv))).upper(), 2)
    disks = sorted(_l(st.get('disks')), key=lambda x: (lv_rank(x.get('drive')), num(x.get('free'))))   # every watched drive, a flagged one first

    def disk_tone(dv, hot='hot', warn='warn'):
        lvd = ps(disk_lv.get(ps(dv))).upper()
        return hot if lvd == 'ACT' else warn if lvd == 'WATCH' else ''

    def disk_rate(dk, short=False):   # rate: GB/h over 11 min; the last hour's net change shows a drop it hides
        r = num(dk.get('rate'))
        h1 = next((x.get('h1') for x in _l(st.get('disks')) if ps(x.get('drive')) == ps(dk.get('drive'))), None)
        rt = f'filling {n1(r)} GB/h' if r >= 0.05 else f'freeing {n1(-r)} GB/h' if r <= -0.05 else 'steady'
        if short:
            return rt
        return rt + ' (11 min)' + (f" · last hour {n1(abs(num(h1)))} GB {'used' if num(h1) < 0 else 'freed'}" if h1 is not None else '')
    mark_f = osp.join(paths.KIT_DIR, 'assets', 'claude-crew-mark.svg')
    mark = re.sub(r'\s+', ' ', re.sub(r'<\?xml[^>]*>\s*', '', jsonio.read_text(mark_f) or '')) if osp.isfile(mark_f) else ''
    day_key = h.day_key
    flag_html, hold_html, hold_i = '', '', []
    if want('flags') or want('holds'):
        info = [f for f in flags if ps(f.get('level')).upper() == 'INFO']
        fixed_i = [f for f in info if ps(f.get('what')).lower().startswith('auto-fixed:')]
        hold_i = [f for f in info if re.match(r'^HOLD \S+:', ps(f.get('what')), re.I)]
        rest_i = [f for f in info if f not in fixed_i and f not in hold_i]

        def hold_row(w):   # a hold row: task (linked) · why (deferred count or who it waits on) · reason, wrapped
            m = re.match(r'^HOLD (?P<t>[^\s:]+):\s*(?P<why>.*?)(?:;\s*release:\s*(?P<cmd>.+))?$', w, re.I)
            tid, why = m.group('t'), ps(m.group('why'))
            m2 = re.search(r'\((?P<k>deferred items|waiting on [^:]+):\s*(?P<l>.+)\)\s*$', why, re.I)
            if m2:
                hk, its = m2.group('k'), [x.strip() for x in re.split(r',(?![^()]*\))', m2.group('l')) if x.strip()]
            else:
                hk, its = '', [why]
            hn = f'{len(its)} deferred' if hk.lower().startswith('deferred') else e(hk) if hk else 'held'
            return f"<li class='f hr'><b class=ht>{task_a(tid)}</b><span class=hn>{hn}</span><span class=hw>{e(', '.join(its))}</span></li>"
        hold_cmd = ss._uniq([re.sub(r'-Task \S+', '-Task <task>', m.group('c').strip(), flags=re.I) for m in (re.search(r';\s*release:\s*(?P<c>.+)$', ps(f.get('what')), re.I) for f in hold_i) if m])
        note_key = lambda w: re.match(r'^(?P<k>[A-Z][A-Z0-9 -]+):\s*(?P<s>\S+)\s+(?P<r>.+)$', w)
        notes = []
        for _, g in ss._group([ps(f.get('what')) for f in rest_i], lambda w: f"{note_key(w)['k']}|{note_key(w)['r']}" if note_key(w) else w):
            if len(g) > 1:
                m0 = note_key(g[0])
                notes.append(f"{m0['k']}: {', '.join(note_key(x)['s'] for x in g)} {m0['r']}")
            else:
                notes.append(g[0])
        if hold_i:
            hc = f"<p class=hc>release: {' '.join(f'<code class=cp title={chr(39)}Click to copy{chr(39)}>{e(c)}</code>' for c in hold_cmd)}</p>" if hold_cmd else ''
            hold_html = f"<ul class=hold>{''.join(hold_row(ps(f.get('what'))) for f in hold_i)}</ul>{hc}"
        flag_html = tabs.needs(h, flags, fixed_i, notes, ss.flag_heat(h, st.get('flagHours'))) if want('flags') else ''
    row_c = None
    if want('runs') or want('trends'):
        try:
            row_c = dl.open_dash_row_cache()   # ended runs' rows and step tables
        except Exception:
            row_c = None
    h['row_c'] = row_c
    up = us.format_usage_html(st.get('usage'), h, runs_only=not want('trends')) if want('runs') or want('trends') else {'pages': None, 'dayRows': []}
    machine_html, day_more = None, []
    from bossy.lib import settings_edit, testplan
    if want('machine') or want('trends'):
        days = _l(st.get('days'))
        fmt = lambda v: '—' if v is None else n1(v)
        nw = st.get('now') or {}
        lv = _l(st.get('live'))
        mem_pct = nw.get('mem') if nw.get('mem') is not None else rnd(100 * used / tot) if tot else None
        mem_free = nw.get('avail') if nw.get('avail') is not None else avail if tot else None

        def dk_tone(dk, ttf):
            dv = ps(dk.get('drive'))
            return disk_tone(dv) or ('' if ttf is None else 'hot' if ttf < 24 else 'warn')
        hr0 = at.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(hours=at.hour - 23)
        d_days = [day_key(i) for i in range(6, -1, -1)]
        tz_rank = lambda dk: 0 if disk_tone(dk.get('drive')) == 'hot' else 1 if disk_tone(dk.get('drive')) else 2
        disk_w = []
        for dk in sorted(_l(nw.get('disks')) or disks, key=tz_rank):
            dv = ps(dk.get('drive'))
            ttf = num(dk['ttf']) if dk.get('ttf') is not None and num(dk['ttf']) < 72 else None   # full-in only under 72 h
            tn = dk_tone(dk, ttf)
            dtot = num(next((x.get('total') for x in disks if ps(x.get('drive')) == dv), None))
            pu = rnd(100 * (dtot - num(dk.get('free'))) / dtot) if dtot else None
            ser = sorted([{'t': dt(x['at']), 'f': num(jsonio.member(x['disks'], dv))} for x in lv if x.get('at') and x.get('disks') and jsonio.member(x['disks'], dv) is not None], key=lambda s: s['t'])
            fh, fd7, fday = [0.0] * 24, 0.0, 0.0
            midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
            for si in range(1, len(ser)):   # filled = free GB dropped between two samples
                dd = max(0.0, ser[si - 1]['f'] - ser[si]['f'])
                fd7 += dd
                if ser[si]['t'] >= midnight:
                    fday += dd
                hi = int((ser[si]['t'] - hr0).total_seconds() // 3600)
                if 0 <= hi <= 23:
                    fh[hi] += dd
            free = []
            for dk0 in d_days:
                fs = [s['f'] for s in ser if s['t'].strftime('%Y-%m-%d') == dk0]
                free.append(fs[-1] if fs else None)
            disk_w.append({'n': f'disk {dv}', 'a': f"{fmt(dk.get('free'))} GB free" + (f' · {pu}% used' if pu is not None else '') + f' · {disk_rate(dk, short=True)}' + (f' · full in {n1(ttf)} h' if ttf is not None else ''),
                           'c': disk_rate(dk), 'tone': tn, 'fnow': dk.get('free'), 'h': fh, 'now': fh[23], 'peak': max(fh), 'avg': sum(fh) / 24, 'day': fday, 'd7': fd7, 'free': free})
        wr = st.get('writes') or {}
        wr_x = {'rows': _l(wr.get('rows')) + disk_w, 'more': _l(wr.get('more')), 'src': ps(wr.get('src'))}   # the drive rows ride the Writes rows
        l24 = [x for x in lv if x.get('at') and dt(x['at']) and dt(x['at']) >= at - datetime.timedelta(days=1)]
        gs = st.get('gate')
        mach_top = ss.machine_top(h, gs, nw, mem_pct, mem_free, tot, num(st.get('keepFree')))
        if want('machine'):
            machine_html = f"<div class=mcol>{ss.res_heat(h, st.get('cpu'), j.get('resources'), l24, tot, used if tot else None, wr_x, st.get('waits'), gs, mach_top)}</div>"
        # kit health per day: sweep s, agents failed / finished, branches and worktrees; 7 d: avg, sum or peak as the row's tooltip says
        d7 = d_days
        d_of = lambda x: dt(x).strftime('%Y-%m-%d') if dt(x) else ''

        def avg_of(vs):
            v1 = [v for v in vs if v is not None]
            return sum(v1) / len(v1) if v1 else None

        def per_day(src, pick, agg):
            out = []
            for dk in d7:
                inn = [x for x in src if d_of(x.get('at')) == dk]
                out.append(agg([pick(x) for x in inn]) if inn else None)
            return out
        sw = per_day([x for x in lv if x.get('secs') is not None], lambda x: num(x['secs']), avg_of)
        d_rec = lambda k: [jsonio.member(next((d for d in days if ps(d.get('day')) == dk), None), k) for dk in d7]
        fd, lf = d_rec('failed'), d_rec('left')
        last_of = lambda vs: vs[-1] if vs else None
        br = per_day([x for x in lv if x.get('br') is not None], lambda x: num(x['br']), last_of)
        wt = per_day([x for x in lv if x.get('wt') is not None], lambda x: num(x['wt']), last_of)
        nn = lambda vs: [num(v) for v in vs if v is not None]
        s7 = lambda vs: ss.compact_num(sum(nn(vs))) if nn(vs) else '—'
        a7 = lambda vs: ss.compact_num(avg_of(vs)) if avg_of(vs) is not None else '—'
        p7 = lambda vs: ss.compact_num(max(nn(vs))) if nn(vs) else '—'
        h_rows = [{'n': 'Sweep time (s)', 'mk': 'sweep-day', 'sub': f"now {fmt(nw.get('secs'))} s" if nw.get('secs') else None,
                   'title': "seconds per sweep, the day's average; 7 d: over all its sweeps" + (f" · slowest step now: {ps(nw.get('slow'))}" if nw.get('slow') else ''), 'v': sw, 't': a7([num(x['secs']) for x in lv if x.get('secs') is not None and d_of(x.get('at')) in d7]), 'keep': True},
                  {'n': 'agents failed', 'mk': 'agents-failed-day', 'title': 'agents that crashed, or left the board failed, blocked or in error; 7 d: sum', 'v': fd, 't': s7(fd), 'cls': 'fh l-act'},
                  {'n': 'agents finished', 'mk': 'agents-left-day', 'title': 'agents that left the board (any status); 7 d: sum', 'v': lf, 't': s7(lf)}]
        kt = st.get('tests') or {}
        if kt and kt.get('byDay'):   # kit tests: short rows, numbers in the cell, detail in its tooltip (kitbag.py tests stats byDay)
            kt_b = [jsonio.member(kt['byDay'], dk) for dk in d7]
            kt_d = lambda k: [num(jsonio.member(b, k)) if b else None for b in kt_b]
            kt_slow = lambda b: ', '.join(f'{ps(s[0])} {n1(s[1])} min' for s in _l((b or {}).get('slow')))
            ii = lambda v: rnd(num(v))

            def kt_cls(c):
                c = c or {}
                return '\n'.join(f"{k} {ii((jsonio.member(c.get('areas'), k) or {}).get('n'))} areas {n1((jsonio.member(c.get('areas'), k) or {}).get('s'))} s · "
                                 f"{ii((jsonio.member(c.get('checks'), k) or {}).get('n'))} checks {n1((jsonio.member(c.get('checks'), k) or {}).get('s'))} s" for k in ('stable', 'flaky', 'failing', 'active', 'young'))
            win = kt.get('window') or {}
            kt_tip = [f"{ps(b.get('runs'))} runs · {ps(b.get('areas'))} areas run · {n1(b.get('min'))} area min · avg {n1(num(b.get('min')) / max(1, ii(b.get('runs'))))} min per run · "
                      f"{ps(b.get('failed'))} checks failed · {ps(b.get('flaky'))} areas flaky\nslowest: {kt_slow(b)}\nper run, as of that day (window {ps(win.get('runs'))} runs / {n1(win.get('days'))} d):\n{kt_cls(b.get('cls'))}"
                      if b else 'no kit-tests run' for b in kt_b]
            kt_wk = kt.get('week') or {}
            kt_see = 'detail: python -X utf8 kitlib/bossy/kitbag.py tests stats | tests audit'
            kc = kt.get('coverage')
            if kc:
                gp = kc.get('gap')
                kt_cov = (f"coverage: {n1(kc.get('pct'))} % of {ii(kc.get('known'))} functions run by {ii(kc.get('tests'))} checks (map {re.sub('T.*$', '', ps(kc.get('at')))}) · uncovered changed lines "
                          + (f"{ii(gp.get('gap'))} of {ii(gp.get('lines'))} ({n1(gp.get('pct'))} % covered)" if gp else 'none recorded')
                          + f" · removal proposals: {ii(kc.get('redundant'))} redundant, {ii(kc.get('dead'))} dead code, {ii(kc.get('idle'))} long-stable · time saved {n1(kt.get('tierSeconds'))} s per run, {ii(kt.get('checkTier'))} checks tiered")
            else:
                kt_cov = 'coverage: no map yet (the next wide run builds it; tests.policy.kit)'
            h_rows += [{'n': 'kit tests min', 'mk': 'kit-tests-min-day', 'sub': f"avg {n1(num(kt_wk.get('min')) / max(1, ii(kt_wk.get('runs'))))} min per run",
                        'title': f"minutes in kit test areas that day (summed per area); 7 d: sum · slowest: {kt_slow(kt_wk)} · {kt_cov} · {kt_see}", 'v': kt_d('min'), 't': n1(kt_wk.get('min')), 'tips': kt_tip},
                       {'n': 'kit tests runs', 'mk': 'kit-tests-runs-day', 'title': f"kit-tests runs that day ({ps(kt_wk.get('areas'))} areas run in 7 d); 7 d: sum · {kt_see}", 'v': kt_d('runs'), 't': f"{ii(kt_wk.get('runs'))}", 'tips': kt_tip},
                       {'n': 'kit tests failed', 'mk': 'kit-tests-failed-day', 'title': f'kit test checks that failed that day (a failed area with none: one); 7 d: distinct · {kt_see}', 'v': kt_d('failed'),
                        't': f"{ii(kt_wk.get('failed'))}", 'cls': 'fh l-act', 'tips': kt_tip},
                       {'n': 'kit tests flaky', 'mk': 'kit-tests-flaky-day', 'title': f'kit test areas whose tree failed and passed that day; 7 d: distinct areas · {kt_see}', 'v': kt_d('flaky'),
                        't': f"{ii(kt_wk.get('flaky'))}", 'cls': 'fh l-watch', 'tips': kt_tip}]
        r_tot = [{'n': 'all branches', 'mk': 'branches-day', 'title': "local branches over all repos, the day's last sample; 7 d: peak", 'v': br, 't': p7(br), 'cls': 'ws'},
                 {'n': 'all worktrees', 'mk': 'worktrees-day', 'title': "worktrees over all repos, the day's last sample; 7 d: peak", 'v': wt, 't': p7(wt), 'cls': 'ws'}]
        for dr in h_rows + r_tot:
            dr['d'] = d7   # Trends aligns the rows by date
        fd_w = sorted([{'d': d7[i], 'n': ii} for i in range(7) for ii in [rnd(num(fd[i]))] if ii], key=lambda x: -x['n'])[:1]
        sg = signals_per_day(d7)
        kh_ex = (f"{s7(fd)} agents failed or crashed, most on {fd_w[0]['d']} ({fd_w[0]['n']})" if fd_w else 'no agent failed or crashed' if nn(fd) else 'no data on failed agents') + (f' · {s7(sg)} new signals' if nn(sg or []) else '')
        day_more = (list(ss.qa_day_rows(h, st.get('qa')) or []) + list(testplan.plan_day_rows(st.get('plan')) or []) + list(up.get('dayRows') or []) + coord_day_row(j.get('sessionHistory'), d7)
                    + [{'hd': 'Kit health', 'g': 'kit', 'ex': e(kh_ex), 'pick': [{'l': 'agents failed', 'mk': ['agents-failed-day']}, {'l': 'new signals', 'd': d7, 'v': sg}]}] + h_rows + list(ss.disk_day_rows(h, st.get('writes'), disk_w, d_days) or [])
                    + list(ss.repo_day_rows(h, st.get('repos'), st.get('sync'), lv, d7, r_tot) or []))

    sess_l = [s for s in _l(j.get('sessions')) if s]
    sh_rows = [x for x in _l(j.get('shells')) if x] or ([x for s in sess_l for a in _l(s.get('agents')) if isinstance(a, dict) for x in _l(a.get('shells'))]
                                                       + [x for s in sess_l for x in _l(s.get('shells'))] + _l(j.get('shells_other')))   # a report from before the merge: grouped shells
    # owner 2026-12-05: Sessions merged into Runs (runs_timeline: Sessions group, Shells rows); the line over the map keeps only what it lacks:
    # the supervising session's live state
    sup =(next((s for s in sess_l if s.get('me')), None) or max((s for s in sess_l if s.get('coordinating')), key=lambda s: ps(s.get('beat')), default=None)
           or (sess_l[0] if sess_l else None))
    sup_line = ''
    if sup:
        nm = ps(sup.get('name')) + (' ' + ps(sup.get('holderPid')) if not sup.get('session') else '')
        coord = bool(sup.get('coordinating'))
        mode = f"<span class='chip {'ok' if coord else 's-fin'}'>{'coordinating' if coord else 'interactive'}</span>"
        ram = f"<span><b>RAM {n1(sup['ram'])} GB</b></span>" if sup.get('ram') is not None else ''
        sup_line = (f"<div class='sup-bar{' coord' if coord else ''}' data-f=session.state>"
                    f"<span class=sup-id><i class=sup-dot aria-hidden=true></i><span translate=no>supervising: <b>{e(nm)}</b></span></span>{mode}"
                    f"<span class=sup-kv><span><span class=sup-k>started</span> <span class=sup-v>{when(sup.get('started'))}</span></span>"
                    f"<span><span class=sup-k>beat</span> <span class=sup-v>{when(sup.get('beat'))}</span></span>{ram}</span></div>")
    sx_p = {}
    if want('settings') or want('head'):
        set_body, set_copy, sx_p, n_keys = _settings_html(h, st)
    css = PAGE_CSS + ss.STATS_CSS
    fav = f"<link rel=icon href='data:image/svg+xml,{urllib.parse.quote(mark, safe='-_.~')}'>" if mark else ''
    title = f"Supervisor {at.strftime('%H:%M')}" + (f' · {n_act} ACT' if n_act else '')
    brand = f'<header class=top><div class=brand>{mark}<span>claude-crew</span></div>{tabs.nav()}'
    io = ss.iso_o(at)
    due_at = (at + datetime.timedelta(minutes=num(due_min))).strftime('%H:%M')
    need = f"{n_act} {'needs' if n_act == 1 else 'need'} action" if n_act else 'nothing needs action'
    head_sec = (f"<span id=nx data-due='{due_at}' data-dn='{e(due_min)}' data-tail='{e(nx_tail)}' data-tz='times: UTC{io[-6:]}' hidden></span>"
                f"<a class='chip {'lv ACT' if n_act else 'ok'}' href='#sec-flags'>{need}</a><span id=lvs class=chip data-rs='{rnd(num(ss.param('dashboard.keepAliveSec')))}' hidden></span>"
                f"<span id=age class='chip ok' data-at='{io}' data-next='{e(next_min)}'></span><span id=kc-title hidden>{e(title)}</span>{ps(sx_p.get('keys'))}")
    tbar = ("<div class=sp></div>"
            "<div class=tb><!--kc:head--><input id=q type=search placeholder='Filter  ( / )' aria-label='Filter the page'><button id=ar class=ib type=button aria-pressed=true aria-label='Auto-refresh on each new sweep' title='Auto-refresh on each new sweep'>"
            "<svg viewBox='0 0 24 24' width=16 height=16 aria-hidden=true><path d='M20 12a8 8 0 1 1-2.3-5.7M20 4v4h-4' fill=none stroke=currentColor stroke-width=2 stroke-linecap=round /></svg></button>"
            "<button id=tt class=ib type=button aria-label='Toggle theme' title='Toggle theme'>"
            "<svg viewBox='0 0 24 24' width=16 height=16 aria-hidden=true><path d='M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z' fill=currentColor /></svg></button></div></header>")
    folds = '<div class=allb><button id=xa class=ga type=button>Expand all</button><button id=xc class=ga type=button>Collapse all</button></div>'
    oc, trends = None, None
    if want('trends'):
        try:
            from bossy.lib import outcomes, usage as usage_mod
            try:
                oc = outcomes.outcome_stats(stats_from=usage_mod.stats_cutoff())
            except Exception:
                oc = None
            try:
                trends = format_delivery_html(oc, up, day_more, ps(up.get('spend')), h=h)
            except Exception as ex:
                trends = f'<p class=m>Trends view failed: {e(str(ex))}</p>'
        except Exception as ex:
            trends = f'<p class=m>Trends view failed: {e(str(ex))}</p>'
    row_full, runs_h = False, None
    if want('runs'):
        try:
            usg = st.get('usage') or {}
            runs_h = sup_line + us.reading_note(usg) + ss.runs_timeline(h, _l(usg.get('runs')), us.board_run_agents(up.get('boardRuns'), agents, _l(j.get('boardLive'))),
                                                 list((up.get('pages') or {}).keys()) or list(_run_pages()), usg.get('at'), _l(usg.get('agentSteps')),
                                                 j.get('sessionHistory'), sess_l, sh_rows, _l(usg.get('coord')), _l((usg.get('unread') or {}).get('hours')))
            row_full = True
        except Exception as ex:
            runs_h = f'<p class=m>Runs view failed: {e(str(ex))}</p>'
    if row_c:
        try:
            dl.save_dash_row_cache(row_c, full=row_full)   # full: every block Runs shows was asked for
        except Exception:
            pass
    pop_js = ss.popover_js()
    if pages is not None and up.get('pages'):
        for pk, pv in up['pages'].items():
            pages[str(pk)] = (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Run {e(pk)}</title><style>{css}</style>"
                              f"<script>try{{var t=localStorage.getItem('kc-theme');if(t)document.documentElement.dataset.theme=t}}catch(e){{}}</script></head><body><main class='wrap rpg'>{ss.label_case(pv)}</main>"
                              f"<script>{pop_js}</script></body></html>")
    as_of = '<span class=asof title="when this section\'s data was gathered: it refreshes in place"></span>'
    secs = {}
    if want('head'):
        secs['head'] = head_sec
    if want('flags'):
        secs['flags'] = section('flags', 'Needs action', '', flag_html, open=True, extra=f'{as_of}<button type=button class=ga data-tg=fl-hist aria-expanded=false>24 h history</button>')
    if want('timeline'):
        secs['timeline'] = section('timeline', 'Time line', f'last {tabs.LANE_HOURS} hours, a lane for each run', tabs.time_line(h, j), open=True, extra=as_of)
    if want('done'):
        secs['done'] = section('done', 'Just finished', '', tabs.finished(h, j), open=True, extra=as_of)
    if want('holds'):
        secs['holds'] = section('holds', 'Promotion holds', len(hold_i), hold_html)
    if want('runs'):
        cnt = ((f"{ps(up.get('nRunning'))} running · " if up.get('nRunning') else '') + (ps(up.get('runsN')) if up.get('runsN') else 'none ended in 7 days')
               + (f' · {len(sh_rows)} live shells' if sh_rows else ''))
        secs['runs'] = section('runs', 'Runs', cnt, f'<p class=fclr hidden>Runs: <b></b> <button type=button>Clear</button></p>{ps(runs_h)}', open=True, extra=as_of)
    if want('machine'):
        secs['machine'] = section('machine', 'Machine and resources', '', ps(machine_html), open=True, extra=as_of)
    if want('trends'):
        secs['trends'] = section('trends', 'Performance', '', us.reading_note(st.get('usage')) + ps(trends), open=True, extra=as_of)
    if want('settings'):
        secs['settings'] = section('settings', 'Settings', n_keys, ps(set_body), open=True, extra=set_copy + as_of)
    secs = {k: ss.label_case(v) for k, v in secs.items()}
    drawn = {'screens': section('screens', 'Test screens', {'h': '…'}, '<p class="tvn empty">Looking for test browsers and phones</p><div class=tvg></div>', open=True),
             'now': section('now', 'Running now', {'h': '…'}, '<p class="thn empty">Looking for agents</p><div class="thl rtl"></div>', open=True),
             'ended': section('ended', 'Finished in the last hours', {'h': '…'}, '<div class=thd></div>', open=True).replace('<details ', '<details hidden ', 1)}
    lay = ss.label_case(f"{brand}{tbar}<main class=wrap>{folds}{tabs.panels(lambda n: drawn.get(n) or f'<!--kc:{n}-->')}<p id=nm class=empty hidden>No match.</p></main>")
    top = (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{'Supervisor' if parts else e(title)}</title>{fav}<style>{css}{SCREENS_CSS}{THOUGHTS_CSS}{tabs.TABS_CSS}</style>"
           "<script>try{var t=localStorage.getItem('kc-theme');if(t)document.documentElement.dataset.theme=t}catch(e){}" + tabs.pick_js() + "</script></head><body>")
    edit_js = settings_edit.edit_js()
    tail = f'<script>{PAGE_JS}</script><script>{ss.STATS_JS}</script><script>{pop_js}</script><script>{dl.live_js()}</script><script>{ps(edit_js)}</script><script>{client_js("screens")}</script><script>{client_js("thoughts")}</script><script>{tabs.TABS_JS}</script></body></html>'
    if not parts:
        return top + re.sub(r'<!--kc:(\w+)-->', lambda m: ps(secs.get(m.group(1))), lay) + tail
    names = ['head'] + [n for k, _, _ in tabs.TABS for n in tabs.files(k)]   # the shell: the head's and the open tab's files by a script tag, then the layout
    shell = (top + "<noscript>This page needs JavaScript.</noscript><script>window.KC_SEC={};KC_T0=Date.now();function kcSec(n,h,t){KC_SEC[n]=[h,t||[]]}</script>"
             + "<script src='/supervise-data/head.js'></script><script>KC_T[KC_TAB].forEach(function(n){document.write(\"<script src='/supervise-data/\"+n+\".js'><\\/script>\")})</script>"
             + f'<script>{dl.boot_js(lay)}</script>' + tail)
    return {'shell': shell, 'secs': secs, 'names': names}


def _settings_html(h, st):
    """The Settings body (a tile per key group; a changed one's tooltip = its 7-day table), TSV button, settings_edit header parts
    -> `(settings_html, copy_btn, sx_p, n_keys)`. "Changed" has one meaning (owner 2026-12-14): a value (key + scope) with a line in the
    change log in the table's 7 days; badge, pill, filter and table all count these."""
    from bossy.lib import supervise_stats as ss
    from bossy.lib.usage import legend
    e, ps, at, fold, dt, num = h.e, ss.ps, h.at, h.fold, ss.dt, ss.num
    set_rows = list((st.get('settings') or {}).items())
    prm = _l(st.get('params'))
    hm = lambda x: (dt(x).strftime('%m-%d %H:%M') if dt(x) else ps(x)) if x else ''   # '' keeps the cell

    def tv(v):
        if v is None:
            return ''
        if isinstance(v, (str, int, float, bool)):
            return ps(v)
        return json.dumps(v, separators=(',', ':'), ensure_ascii=False, default=lambda x: x.isoformat() if hasattr(x, 'isoformat') else str(x))

    def t_src(s, note, dflt):   # state (· suffix: config) -> words; pinned / frozen / shadow kept
        if re.search(r'· |config|override|local', s, re.I):
            return 'local config' + (f' (default {ps(dflt)})' if ps(dflt) != '' else '')
        if re.match('^(live|approved|learned)', s, re.I):
            return f"learned ({s}{f', {note}' if note else ''})"
        if re.match('^default', s, re.I):
            return 'default'
        return s + (f' ({note})' if note else '')
    from bossy.lib import settings_edit
    pd = {(ps(p['key']), ps(p.get('ctx'))): p for p in _l(st.get('paramDays')) if p.get('key') and p.get('last')}
    sx_all = [r for r in (st.get('setx') or {}).get('rows') or [] if r]
    par = {ps(r.get('k')): ps(r['p']) for r in sx_all if r.get('p')}   # a map entry counts as its map's key
    pd_keys = {par.get(k, k) for k, _ in pd}
    for r in sx_all:   # the week chip: the same changes, the same 7 days
        r['s'] = [s for s in r.get('s') or [] if s != 'week'] + (['week'] if ps(r.get('k')) in pd_keys else [])
    sx_p = settings_edit.edit_parts(st.get('setx'), e, prm)
    sx_r, sx_f, sx_ly, prm_k = sx_p.get('rows') or {}, sx_p.get('f'), sx_p.get('ly'), sx_p.get('prmK') or {}
    prm_e = {}
    tun = []
    for p in prm:
        key, ctx = ps(p.get('key')), ps(p.get('ctx'))
        if not (ctx not in ('', '_') or prm_k.get(key) or not sx_r.get(key)):
            continue
        p1 = sx_r.get(key)
        top = ctx in ('', '_')
        pe = None if top else sx_r.get(f'{key}.{ctx}')
        if pe:
            prm_e[pe.get('k')] = 1
        s1 = t_src(ps(p.get('source')), ps(p.get('learned')), None)
        if top and p1 and not _sx_call(sx_ly, p1) and s1.lower().startswith('local config'):
            s1 = 'default'   # no layer sets it
        try:
            chg_at = paths.kit_stamp('stored', dt(p.get('changed'))) if dt(p.get('changed')) else ''
        except Exception:
            chg_at = ''
        src = pe or p1 or {}
        tun.append({'key': key, 'ctx': '' if top else ctx, 'ent': ps(pe.get('e')) if pe else None, 'ek': ps(pe.get('k')) if pe else None, 'raw': p.get('value'), 'val': tv(p.get('value')), 'dflt': tv(p.get('default')),
                    'src': s1, 'chg': hm(p.get('changed')), 'chgAt': chg_at, 'why': ps(p.get('why')), 'f': _sx_call(sx_f, pe or p1),
                    'ed': bool((top and p1 and not p1.get('lk')) or (pe and not pe.get('lk'))), 'lk': ps(src.get('lk')), 'ly': _sx_call(sx_ly, pe or p1), 'ds': ps(src.get('ds')), 'lr': ps(src.get('lr')),
                    'ln': 'learning: collecting' if top and p1 and p1.get('rule') and re.match('^default', ps(p.get('source')), re.I) else None})
    if sx_r:
        tun += list(settings_edit.key_rows(sx_p, prm_e, tv, hm) or [])
    else:
        for sk, sv in set_rows:
            if prm_k.get(sk):
                continue
            has_src = isinstance(sv, dict) and 'source' in sv
            tun.append({'key': sk, 'ctx': '', 'val': tv(sv.get('value') if has_src else sv), 'dflt': tv(sv.get('default')) if has_src else '',
                        'src': t_src(ps(sv.get('source')), '', sv.get('default')) if has_src else '', 'chg': '', 'why': ''})
    cid = lambda r: (r['key'], r['ctx']) if r.get('ctx') else (r.get('ek') or r['key'], '')   # a row's change: key + scope, a map entry by its own key
    for r in [r for r in tun if r.get('ctx') and (r.get('ek'), '') in pd]:   # a scope set by hand (logged as its map entry): the learned row's own change, once
        a, b = pd.pop((r['ek'], '')), pd.get(cid(r))
        pd[cid(r)] = a if not b else {**max(a, b, key=lambda p: ps(p['last'])), 'days': [x or y for x, y in zip(a.get('days') or [None] * 7, b.get('days') or [None] * 7)]}
    for k, c in sorted(set(pd) - {cid(r) for r in tun}):   # a changed value no row holds (a repo / kind scope, or one gone since)
        tun.append({'key': k, 'ctx': c, 'raw': pd[(k, c)].get('cur'), 'val': tv(pd[(k, c)].get('cur')), 'dflt': '', 'src': 'local config' if c.startswith(('repo ', 'kind ')) and pd[(k, c)].get('cur') is not None else '', 'chg': hm(pd[(k, c)]['last']), 'why': ps(pd[(k, c)].get('why')), 'f': _sx_call(sx_f, sx_r.get(k))})
    for r in tun:
        r['c7'] = cid(r) in pd
        r['f'] = ' '.join([t for t in ps(r.get('f')).split() if t != 's:week'] + (['s:week'] if r['c7'] else []))
    tun = [r for r in tun if r['c7'] or board_shown(sx_r.get(r['key']))]   # a kit-tuned key is off the board except its values that changed; a group left with no key gets no tile
    is_num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    pv = lambda v: 'default' if v is None or ps(v) == '' else ss.fnum(v, '0.##') if is_num(v) else tv(v)

    def p_scope(c):
        out = []
        for part in [x for x in ps(c).split('|') if x and x != '_']:
            pp = [x for x in re.split(r'[\\/]', part) if x]
            out.append('/'.join(pp[-2:]) if len(pp) > 2 else '/'.join(pp))
        return ' · '.join(out)
    src_k = lambda s: 'l' if s.lower().startswith('learned') else 's' if s.lower().startswith('shadow') else 'c' if s.lower().startswith('local') else 'd' if s.lower() in ('', 'default') else 'o'
    src_w = {'l': 'learned', 's': 'shadow', 'c': 'local', 'd': 'default'}

    def short(v):   # a tooltip cell: 81k; the group's open table keeps the full value
        s = 'default' if v is None or ps(v) == '' else (ss.compact_num(v) if abs(v) >= 1e3 else ss.fnum(v, '0.##')) if is_num(v) else tv(v)
        return s if len(s) <= 18 else s[:17] + '…'

    def day_cell(x):
        f, t = x.get('f'), x.get('t')
        d = 'rs' if t in (None, '') else ('up' if t > f else 'dn') if is_num(f) and is_num(t) and t != f else 'ch'
        a, b = (pv(f), pv(t)) if is_num(f) and is_num(t) and short(f) == short(t) else (short(f), short(t))
        return f"<td data-d={d}>{'' if f is None else e(a)}→\u200b{e(b)}{f' <small>×{num(x.get(chr(99))):g}</small>' if num(x.get('c')) > 1 else ''}</td>"

    def tip7(gid, gname, rows):   # the group's 7-day table, shown by its tile (page JS: data-tip=#tt-<id>); head row and legend: template tt7, once
        rows = sorted(rows, key=lambda r: ps(pd[cid(r)]['last']), reverse=True)
        top = [r for r in rows if pd[cid(r)].get('days')]
        name = lambda r: cid(r)[0].removeprefix(f'{gname}.') + (f" · {p_scope(r['ctx'])}" if r.get('ctx') else '')
        trs = ''.join(f"<tr><td>{e(name(r))}</td>{''.join(day_cell(x) if x else '<td></td>' for x in pd[cid(r)]['days'])}<td>{e(short(r.get('raw')))}</td></tr>" for r in top)
        return (f"<template id=tt-{gid}><div class=tp-pt><b>{e(ss.format_label(gname, humanize=True))}</b><span>{len(rows)} value{'' if len(rows) == 1 else 's'} changed in 7 days</span></div>"
                f"<table><tbody>{trs}</tbody></table><div class=tp-pmo data-n={len(rows)}{'' if len(rows) > len(top) else ' hidden'}>+{len(rows) - len(top)} more</div></template>")
    days7 = [(at - datetime.timedelta(days=i)).strftime('%a %d') if i else 'Today' for i in range(6, -1, -1)]
    tip_head = (f"<template id=tt7><table><thead><tr><th>Key · scope</th>{''.join(f'<th>{d}</th>' for d in days7)}<th>Now</th></tr></thead></table>"
                "<div class=tp-ph><i class='lgk pu'></i>Up <i class='lgk pw'></i>Down · dashed = first value, text or reset to default</div></template>") if pd else ''

    def ctx_p(c):   # a scope 'kind|path' -> kind and path columns; a lone path-like scope -> path
        if not c:
            return ['', '']
        if '|' in c:
            return c.split('|', 1)
        return ['', c] if re.search(r'[\\/]|^\.', c) else [c, '']
    c7_first = lambda g: (-int(any(r.get('c7') for r in g[1])), g[0].lower())
    tun_g = []
    for gname, grp in sorted(ss._group(tun, lambda r: ps(r['key']).split('.')[0]), key=c7_first):
        gp = f'{gname}.'
        gid = e(re.sub(r'[^\w-]', '-', gname))
        ch = [r for r in grp if r['c7']]
        g7 = len(ch)
        g_n = len(ss._uniq([r['key'] for r in grp]))   # keys, not rows
        gk = ['c' if src_k(ps(r.get('src'))) == 'o' else src_k(ps(r.get('src'))) for r in grp]   # pinned / env: counted as local
        g_mix = [{'k': k, 'l': src_w[k], 'n': gk.count(k)} for k in ('l', 's', 'c', 'd')]
        g_say = f"{gname}: {g_n} key{'' if g_n == 1 else 's'}, {f'{g7} value' + ('' if g7 == 1 else 's') + ' changed in 7 days' if g7 else 'none changed in 7 days'}, {', '.join(f'{x[chr(110)]} {x[chr(108)]}' for x in g_mix if x['n'])}"
        g_bar = f"<span class=tgx aria-hidden=true>{''.join(f'<i class=p{x[chr(107)]} style={chr(39)}flex-grow:{x[chr(110)]}{chr(39)}></i>' for x in g_mix if x['n'])}</span>"
        cp_of = lambda r: [ps(r.get('ent')), ''] if r.get('ent') else ctx_p(ps(r.get('ctx')))
        cps = [cp_of(r) for r in grp]
        has_k, has_p = any(c[0] for c in cps), any(c[1] for c in cps)
        rows_g = []
        for _, kg in sorted(ss._group(grp, lambda r: r['key']), key=c7_first):
            sk_s = lambda x: (x is None, ps(x).lower())
            rows_g += sorted(kg, key=lambda r: (int(not r.get('hd')), -int(bool(r.get('c7'))), sk_s(r.get('ctx')), sk_s(r.get('ent'))))
        trs = []
        for r in rows_g:
            sk = src_k(ps(r.get('src')))
            cp = cp_of(r)
            ft = f"{pv(pd[cid(r)].get('lf'))} → {pv(pd[cid(r)].get('cur'))}" if r['c7'] else ''
            sl = r['ly'] if r.get('ly') and sk in ('c', 'o') else src_w.get(sk) or re.split(r'[\s(]', ps(r.get('src')))[0]
            kk = r.get('ek') or r['key']
            trs.append(f"<tr class='f{' c7' if r.get('c7') else ''}{' thd' if r.get('hd') else ''}' data-k='{e(kk)}'{f' data-f={chr(39)}{e(r.get(chr(102)))}{chr(39)}' if r.get('f') else ''}"
                       f"{f' data-ln={chr(39)}{e(r.get(chr(108) + chr(110)))}{chr(39)}' if r.get('ln') else ''}><td class=tk{f' data-s={chr(39)}{e(r[chr(107) + chr(101) + chr(121)])}{chr(39)}' if kk != r['key'] else ''} title='{e(ps(kk) + (f' · {ps(r.get(chr(119) + chr(104) + chr(121)))}' if r.get('why') else ''))}'>"
                       f"{e(r['key'][len(gp):] if ps(r['key']).startswith(gp) else r['key'])}</td>"
                       f"<td class=tds>{e(r.get('ds'))}</td><td class=tds>{e(r.get('lr'))}</td>"
                       + (f'<td class=pth>{e(cp[0])}</td>' if has_k else '') + (f"<td class=pth{f' title={chr(39)}{e(cp[1])}{chr(39)}' if cp[1] else ''}>{e(cp[1])}</td>" if has_p else '')
                       + f"<td class='tv{' tve' if r.get('ed') else ''}'{' tabindex=0' if r.get('ed') else (f' title={chr(39)}' + e('read-only: ' + ps(r.get('lk'))) + chr(39)) if r.get('lk') else ''}>"
                       f"{'<i class=slk aria-hidden=true></i>' if r.get('lk') else ''}{e(r.get('val'))}</td><td class=tv>{e(r.get('dflt'))}</td>"
                       + ('<td></td>' if r.get('hd') else f"<td{'' if (r.get('src') or 'default') == sl else f' title={chr(39)}{e(r[chr(115) + chr(114) + chr(99)])}{chr(39)}'}><i class='lgk p{'c' if sk == 'o' else sk}'></i>{e(sl)}</td>")
                       + f"<td{f' data-s={chr(39)}{e(r.get(chr(99) + chr(104) + chr(103) + chr(65) + chr(116)))}{chr(39)}' if r.get('chgAt') else ''}>{e(ps(r.get('chg')) + (f' · {ft}' if ft else '')) if r.get('chg') else ''}</td></tr>")
        cols = ['key|11%', 'what it does|21%', "how it's learned|21%"] + (['scope|7%'] if has_k else []) + (['path|auto'] if has_p else []) + ['value|9%', 'default|8%', 'source|7%', f"changed · from → to|{'10%' if has_p else 'auto'}"]
        tbl = (f"<div class=tw><table class=tkt><colgroup>{''.join(f'<col style={chr(39)}width:{c.split(chr(124))[1]}{chr(39)}>' for c in cols)}</colgroup><thead><tr>"
               f"{''.join(f'<th aria-sort=none><button type=button class=tks>{e(c.split(chr(124))[0])}</button></th>' for c in cols)}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>")
        bdg = f'<span class=bdg>{g7} changed</span>' if g7 else ''
        tun_g.append(f"<button type=button class='tgb{' c7g' if g7 else ''}' id=tg-{gid} aria-expanded=false aria-controls=tp-{gid} aria-label='{e(g_say)}'{f' data-tip=#tt-{gid}' if g7 else ''}><span class=tgh><span class=tgn{'' if g7 else f' title={chr(39)}{e(gname)}{chr(39)}'}>{e(gname)}</span><small>{g_n}</small></span>"
                     f"<span class=tgm>{bdg}</span>{g_bar}</button>"
                     f"<section class='tgp f{' c7g' if g7 else ''}' id=tp-{gid} data-t=tg-{gid} aria-label='{e(gname)} keys'><div class=tph><b>{e(ss.format_label(gname, humanize=True))}</b><small>{g_n} key{'' if g_n == 1 else 's'}</small>{bdg}"
                     f"<button type=button class=tpx aria-label='Close {e(gname)}' title='Close (Esc)'>×</button></div>{tbl}</section>{tip7(gid, gname, ch) if g7 else ''}")
    n_keys = len(ss._uniq([r['key'] for r in tun]))
    n_c7 = len([r for r in tun if r['c7']])
    tg_bar = ("<div class=tgc><input id=tgq type=search placeholder='Search keys' aria-label='Search settings keys'><button type=button class=tgk data-tga=ch aria-pressed=false>Changed only</button>"
              "<button type=button class=tgk data-tga=all aria-pressed=false>Expand all</button><button type=button class=tgk data-tga=none>Collapse all</button>"
              + (f'<span class=tgst><span class=pill>{n_keys} keys</span><span class=pill title="a value = a key, or one scope of it (a role, a repo)">{n_c7} value{"" if n_c7 == 1 else "s"} of {len(pd_keys)} key{"" if len(pd_keys) == 1 else "s"} changed in 7 days</span></span>' if tun else '') + '</div>')
    t_leg = legend("bar: <i class='lgk pl'></i>learned <i class='lgk ps'></i>shadow <i class='lgk pc'></i>local <i class='lgk pd'></i>default · <span class=bdg>n changed</span> = values changed in 7 days",
                   'a tile = a key group; its bar = the share of its keys from each source (shadow = proposed, not applied; local = set in config or pinned) · a changed value = a key or one scope of it (a role, a repo): point at or focus its tile for the 7-day table · tap a tile or press Enter: its keys open under its row; '
                   'again or Esc closes · Expand all = every group as a list · tap a table header to sort · chips filter')
    t_tsv = "key\twhat it does\thow it's learned\tscope\tpath\tvalue\tdefault\tsource\tchanged · from → to\twhy"   # header only: the page JS reads the rows from the tables
    t_copy = f"<button type=button class='chip tsv' data-tsv='{e(t_tsv)}' title='the {len(tun)} rows as tab-separated text'>copy as TSV</button>"
    t_set = fold('set-keys', 'Keys', '' if tun else 0, f"{tg_bar}{ps(settings_edit.filter_chips(tun, sx_r, ps((st.get('setx') or {}).get('mode')), e))}{ps(sx_p.get('note'))}<div class=tgs data-mk=params-now>{''.join(tun_g)}</div>{tip_head}{t_leg}", cls='sub')
    return t_set, t_copy, sx_p, n_keys


def board_shown(row):
    """A Settings key on the board (owner 2026-12-10): board shown, or a person changed it, or it needs a word (class b, c)."""
    row = row or {}
    return not row.get('bh') or row.get('c') in ('b', 'c') or 'changed' in (row.get('s') or [])


_SUB_FOLD = re.compile(r"<details class='sec sub[^']*' id=sec-([\w-]+)(?: open)?><summary><h3>(.*?)</h3>(.*?)</summary>(?:<div class=bd>(.*)</div>)?</details>", re.S)


def merge_folds(inner):
    """A section body of sub folds only (owner 2026-12-10, page-wide): one fold -> its body (its count and extra -> the section summary);
    2+ adjacent folds -> one body, each a subhead + body. -> (inner, summary tail)."""
    segs, depth, start, last = [], 0, 0, 0
    for m in re.finditer(r'<details\b|</details>', inner):
        if m.group() != '</details>':
            if not depth:
                segs.append(inner[last:m.start()])
                start = m.start()
            depth += 1
        elif depth:
            depth -= 1
            if not depth:
                segs.append(inner[start:m.end()])
                last = m.end()
    segs.append(inner[last:])
    folds = [s for s in segs if s.startswith('<details')]
    subs = [_SUB_FOLD.fullmatch(s) for s in folds]
    if depth or not subs or not all(subs) or any(s.strip() for s in segs if not s.startswith('<details')):
        return inner, ''
    if len(subs) == 1:
        return subs[0].group(4) or '', subs[0].group(3)
    return ''.join(f"<div class=mfh data-sub={m.group(1)}><h3>{m.group(2)}</h3>{m.group(3)}</div>{m.group(4) or ''}" for m in subs), ''


# ---- delivery: the Performance band (moved from outcomes.py)
def format_delivery_html(s, up, more=(), blocks='', clock=None, h=None):
    """Render the dashboard's Trends band (tiles, day heatmap row groups, blocks, and task list) using page helper methods `h`."""
    from bossy.lib import task_clock as tcm
    if clock is None:
        try:
            clock = tcm.task_clock(h.at)
        except Exception:
            clock = None
    if not s:
        s = {'kpi': {}, 'tasks': [], 'repos': []}   # no outcome stats yet: the rest still shows
    up = up or {}
    bk = OUTCOME_BUCKETS
    tone = {'r0': 'sage', 'r1': 'slate', 'r2': 'watch', 'r3': 'plum', 'rna': 'pale', 'back': 'act', 'wait': 'none'}
    e, n1, at = h.e, h.n1, h.at
    since = _at(s.get('kpiSince')) if s.get('kpiSince') else None
    stasks = list(s.get('tasks') or [])

    reset = f"; tasks started since the stats reset ({since.astimezone().strftime('%m-%d %H:%M')})" if since else ''

    def tile(label, v, u, sub, n, shown=''):
        few = f'; n {n} is under 5: too few to read' if n < 5 else ''
        return {'v': n1(v) if v is not None else '—', 'u': u if v is not None else None, 'l': shown or f'{label} · n {n}', 't': 'few' if n < 5 else None,
                'tip': f'{label}: {sub}{reset}{few}'}
    k = s.get('kpi') or {}
    wy_n = lambda w, ts: len([t for t in ts if t.get('back') and _s(t.get('why')) == w])

    def wy_of(ts):
        nr = wy_n('', ts)
        return f"own QA checks failed {wy_n('qa', ts)} · reopened (MRs after promoted) {wy_n('reopened', ts)}{f' · reason not recorded {nr}' if nr else ''}"
    wy_split = wy_of(stasks)
    wy_tile = wy_of([t for t in stasks if t.get('startAt') and _at(t['startAt']) >= since]) if since else wy_split
    g = lambda key: k.get(key)
    kt = [tile('QA first pass', g('first'), '%', f"{_s(g('firstOf'))} tasks QA'd clean on the first run", _int(g('firstN'))),
          tile('came back', g('back'), '%', f"{_s(g('backOf'))} tasks: {wy_tile} (a [Bug] under a task never counts)", _int(g('backN')),
               f"came back · {_s(g('backOf')).replace('/', ' of ')} {'started since reset' if since else 'tasks'}"),
          tile('median fix rounds', g('rounds'), '', f"over {_s(g('roundsOf'))} tasks with recorded rounds (a wave report, or the goals doc's Rounds table for an agent outside a workflow)", _int(g('roundsOf'))),
          tile('agent start to promoted, p50', g('start'), ' h', f"over {_s(g('startOf'))} promoted tasks (start: the first build run naming the task, else its first MR)", _int(g('startOf'))),
          tile('first MR to promoted, p50', g('hours'), ' h', f"over {_s(g('hoursOf'))} promoted tasks (from the opening of its first MR at the git host; a task whose opening time is not known is left out)", _int(g('hoursOf'))),
          tile('tasks with 1 MR to promoted, p50', g('one'), ' h', f"first MR to promoted over {_s(g('oneOf'))} tasks with one MR", _int(g('oneOf'))),
          tile('tasks with 2+ MRs to promoted, p50', g('multi'), ' h', f"first MR to promoted over {_s(g('multiOf'))} tasks with 2+ MRs", _int(g('multiOf')))]
    tiles_html = re.sub(r'^<div class=tls>|</div>$', '', h.tiles(kt))
    tiles = f"<div class=tls data-mk=trend-tiles>{tiles_html}{_s(up.get('tpm'))}{_s(up.get('tiles'))}</div>{_s(up.get('ocList'))}"
    dy = _list(up.get('days'))

    def day_of(iso):
        t = _at(iso) if iso else None
        return t.astimezone().strftime('%Y-%m-%d') if t else ''
    back_days = lambda t: _uniq([day_of(x) for x in t.get('backs') or [t.get('backAt')] if x])   # every day it came back, not only the first
    closed, back = {}, {}
    for t in stasks:
        c = day_of(t.get('closedAt'))
        if c:
            closed.setdefault(c, []).append(t['id'])
        for b in back_days(t):
            back.setdefault(b, []).append(t['id'])
    no_mr = len([t for t in stasks if not t.get('repos')])
    flight = {'open': ('in progress', ''), 'review': ('review', ''), 'promoted': ('promoted', 'ws'), 'intest': ('in test', 'fh l-watch'), 'failedTesting': ('failed testing', 'fh l-act')}
    st_of = lambda st: 'intest' if st in ('deployed', 'untested') else (st if st in flight else '')   # passed: done, not in flight
    fl = [{'id': t['id'], 'b': st_of(t.get('stage'))} for t in stasks if st_of(t.get('stage'))]
    mrs = [m for m in _list(up.get('mrs')) if m.get('ref')]
    dk = [_s(d.get('day')) for d in dy] or [(at - datetime.timedelta(days=i)).strftime('%Y-%m-%d') for i in range(6, -1, -1)]
    nd = len(dk)

    def align(r):   # a $More row's values by its own dates (d), onto this map's days
        if not r.get('d'):
            return r
        r2 = dict(r)
        ix = {str(d): i for i, d in enumerate(r['d'])}
        for fk in ('v', 'tips', 'so', 'tx', 'dt', 'sb'):
            if r.get(fk):
                r2[fk] = [r[fk][ix[d]] if d in ix and ix[d] < len(r[fk]) else None for d in dk]
        return r2
    repo_of = lambda ref: re.split(r'[!#]', str(ref))[0]
    lead_all = fmt.lower_median([float(m['lead']) for m in mrs if m.get('lead') is not None])

    def id_list(l):
        l1 = [x for x in l if x]
        return f"{', '.join(str(x) for x in l1[:8])}{f' +{len(l1) - 8}' if len(l1) > 8 else ''}"
    day_card = ''
    if nd:
        repo_rows = []
        names = _uniq([n for n in [_s(r.get('name')) for r in _list(config.value('repos', []))] + [repo_of(m['ref']) for m in mrs] if n])
        for rn in names:
            per = [[m for m in mrs if repo_of(m['ref']) == rn and _s(m.get('day')) == d] for d in dk]
            tot = sum(len(p) for p in per)
            bk_r = [{'d': d, 'id': t['id']} for t in stasks if rn in t.get('repos', []) for d in back_days(t)]
            lr = fmt.lower_median([float(m['lead']) for m in mrs if repo_of(m['ref']) == rn and m.get('lead') is not None])
            tips = []
            for i in range(nd):
                m0 = per[i]
                lt = fmt.lower_median([float(m['lead']) for m in m0 if m.get('lead') is not None])
                b0 = [x['id'] for x in bk_r if x['d'] == dk[i]]
                ids0 = f": {id_list([m['ref'] for m in m0])}" if m0 else ''
                lt0 = f' · lead time p50 {n1(lt)} h' if lt is not None else ''
                bk0 = f' · came back: {id_list(b0)}' if b0 else ''
                tips.append(f'{len(m0)} MR(s) merged{ids0}{lt0}{bk0}')
            repo_rows.append({'n': rn, 'id': True, 'mk': f'mrs-day-{rn}', 'cls': 'fh l-mr', 't': str(tot),
                              'title': f"{rn}: {tot} MR(s) merged in {nd} days{f' · lead time p50 {n1(lr)} h (open -> merged)' if lr is not None else ''}",
                              'v': [float(len(p)) for p in per], 'tips': tips})
        day_runs = up.get('dayRuns') or {}
        runs_of = lambda d: [x.get('label') if _s(x.get('label')).strip() else x.get('run') for x in _list(day_runs.get(d) if isinstance(day_runs, dict) else None)]
        fv_of = lambda p: [f'{p}{d}' for d in dk]   # a closed / came-back cell filters the tasks, a runs cell the runs

        def sum_row(n, cls, what, lists, ft, fv):
            cs = [len([x for x in l if x]) for l in lists]
            return {'n': n, 'mk': f"{n.replace(' ', '-')}-day", 'cls': cls, 'ft': ft, 'fv': fv, 'v': [float(c) for c in cs], 't': str(sum(cs)),
                    'tips': [f"{cs[i]} {what}{f': {id_list(lists[i])} · click: list them' if cs[i] else ''}" for i in range(nd)]}
        sum_rows = [sum_row('tasks closed', '', 'closed', [closed.get(d, []) for d in dk], '#oc-tasks', fv_of('dc')),
                    sum_row('came back', 'fh l-act', 'came back', [back.get(d, []) for d in dk], '#oc-tasks', fv_of('db')),
                    sum_row('runs started', 'fh l-fixed', 'run(s) started', [runs_of(d) for d in dk], '#sec-runs', fv_of('d'))]
        # tasks by outcome (owner 2026-11-24): a row per bucket, a cell = its tasks whose last change fell on the day (came back: every day it did)
        t_days = lambda t: t['bucket'] == 'back' and back_days(t) or [day_of(t.get('at'))]
        ob_cls = {'back': 'fh l-act', 'wait': ''}
        repo_tx = lambda t: ', '.join(t['repos']) if t.get('repos') else 'no MR'
        ob_rows = []
        for kk in bk:
            ts = [t for t in stasks if t['bucket'] == kk]
            per = [[t for t in ts if d in t_days(t)] for d in dk]
            cnt = {}
            for t in ts:
                for x in (t['repos'] or ['no MR']):
                    cnt[x] = cnt.get(x, 0) + 1
            rc = [f'{n} {c}' for n, c in sorted(cnt.items(), key=lambda x: (-x[1], x[0].lower()))]
            per_repo = f", per repo: {', '.join(rc)}" if rc else ''
            ob_tips = [f"{len(l)} task(s): {id_list([t0['id'] + f' ({repo_tx(t0)})' for t0 in l])} · click: list them" if l else f'{len(l)} task(s)' for l in per]
            ob_rows.append({'n': bk[kk], 'sub': ' · '.join(rc), 'mk': f'tasks-{kk}-day', 'cls': ob_cls.get(kk, 'ws'), 't': str(sum(len(p) for p in per)), 'ft': '#oc-tasks', 'fv': [f'o{kk}{d}' for d in dk],
                            'title': f"{bk[kk]}: {len(ts)} task(s) in {s.get('days') or '?'} days{per_repo} · a cell: those whose last change fell on that day · 7 d: the cells' sum",
                            'v': [float(len(p)) for p in per], 'tips': ob_tips})
        # work in flight (owner 2026-11-25): a past day = its tasks at that day's end (stageDays), today = now; only today's cell filters
        sd = s.get('stageDays') if isinstance(s.get('stageDays'), dict) else {}
        f_rows = []
        for kk, (fname, fcls) in flight.items():
            ids = [x['id'] for x in fl if x['b'] == kk]
            per = [ids if i == nd - 1 else ([x.get('id') for x in _list(sd[dk[i]]) if st_of(_s(x.get('stage'))) == kk] if dk[i] in sd else None) for i in range(nd)]
            tips = []
            for i in range(nd):
                l = [x for x in (per[i] or []) if x]
                if per[i] is None:
                    tips.append('no status record')
                elif i == nd - 1:
                    tips.append(f"{len(l)} task(s) now{f': {id_list(l)} · click: list them' if l else ''}")
                else:
                    tips.append(f"{len(l)} task(s) at the day's end{f': {id_list(l)}' if l else ''}")
            f_rows.append({'n': fname, 'mk': f'flight-{kk}', 'cls': fcls, 't': str(len(ids)), 'ft': '#oc-tasks', 'fv': [f'st:{kk}' if i == nd - 1 else '' for i in range(nd)],
                           'title': f"{fname}: {len(ids)} task(s) now (right column) · a past day: its tasks at the day's end",
                           'v': [None if per[i] is None else float(len(per[i])) for i in range(nd)], 'tips': tips})
        mr_tx = [f"{r['n']} {r['t']}" for r in sorted([r for r in repo_rows if _int(r['t'])], key=lambda r: (-_int(r['t']), r['n'].lower()))]
        ck_line = tcm.clock_line(clock) if _list(clock) else ''
        mr_part = f" ({' · '.join(mr_tx)})" if mr_tx else ''
        ck_part = f' · {ck_line}' if ck_line else ''
        dl_ex = f"{len(mrs)} MRs merged{mr_part} · {sum_rows[0]['t']} tasks closed · {sum_rows[1]['t']} came-back events in {nd} d{ck_part}"
        ob_n = lambda ks: len([t for t in stasks if t['bucket'] in ks])
        kfirst = k.get('first')
        ob_ex = f"passed {ob_n(('r0', 'r1', 'r2', 'r3', 'rna'))} · came back {ob_n(('back',))} of {len(stasks)} tasks{f' ({wy_split})' if ob_n(('back',)) else ''} · not tested yet {ob_n(('wait',))}{f' · QA first pass {kfirst}%' if kfirst is not None else ''}"
        # test checks join the outcome group (owner 2026-11-26): their header's line after the outcomes', their rows under it
        more = [m for m in (more or []) if m]
        qa_h = next((m for m in more if m.get('g') == 'qa' and m.get('hd')), None)
        more = [m for m in more if not (m.get('g') == 'qa' and m.get('hd'))]
        p_grp = perf_day_rows(s.get('tasks') or [], dk, now=at)
        more_merged = []
        for idx_m, m in enumerate(more):
            more_merged.append(align(m))
            if not m.get('hd') and (idx_m + 1 == len(more) or more[idx_m + 1].get('hd')):
                cur_g = next((more[j].get('g') for j in range(idx_m, -1, -1) if more[j].get('hd')), '')
                if cur_g in ('usage', 'kit') and p_grp.get(cur_g):
                    more_merged.extend(p_grp.pop(cur_g))
        grp = lambda gname, hd, cn, ex='': {'hd': hd, 'g': gname, 'cn': cn, 'ex': ex}
        for gk_x, g_label in (('usage', 'Usage'), ('kit', 'Kit health')):
            if p_grp.get(gk_x):
                more_merged.extend([grp(gk_x, g_label, '')] + p_grp[gk_x])
        qa_ex = f" &#183; {e(_s(qa_h.get('cn')) + ' checks')} {_s(qa_h.get('ex'))}" if qa_h else ''
        pick = lambda l1, mk1, l2, mk2: [{'l': l1, 'mk': mk1}, {'l': l2, 'mk': mk2}]   # the group row's two totals per day (supervise_cards.day_pick)
        all_rows = ([dict(grp('mr', 'Delivery', '', e(dl_ex)), pick=pick('MRs merged', ['mrs-day-'], 'tasks closed', ['tasks-closed-day']))] + repo_rows + sum_rows + f_rows + p_grp.get('mr', [])
                    + [dict(grp('out', 'Outcomes and test checks' if qa_h else 'Tasks by outcome', len(stasks), f'{e(ob_ex)}{qa_ex}'),
                            pick=pick('passed', [f'tasks-{x}-day' for x in ('r0', 'r1', 'r2', 'r3', 'rna')], 'came back', ['tasks-back-day']))]
                    + ob_rows + p_grp.get('out', []) + more_merged)
        legend = h.legend(f'outlined = today · {h.split_legend()}', "a cell = that day's value, shaded by the row's peak · the right column: 7 days (sum, or as the row's tooltip says) · a group header folds its rows · a click on a task row's cell or runs started filters the tasks and runs · est. cost and tokens: a tile per type, each shaded by its own 7-day peak; a narrow cell shows the total over a bar · hover a cell for every value and its cost")
        day_card = h.fold('dl-days', 'Per day', f"{len(mrs)} MRs{f' · lead time p50 {n1(lead_all)} h' if lead_all is not None else ''}",
                          f"{h.day_heat(all_rows, dk, 'series · day')}{legend}{f'<p class=m>{no_mr} task(s) without an MR (outcome rows: no MR)</p>' if no_mr else ''}",
                          open=True, tag='h4', cls='sub st uc dlr')
    # the tasks behind a click; a task with a clock: its clock on the row, a clocked task with no outcome record lists under in progress
    ck = {_s(c.get('task')): c for c in _list(clock)}

    def ck_of(i):
        c0 = ck.pop(str(i), None)
        return tcm.format_cell(c0, True) if c0 else ''
    rows = []
    for t in stasks:
        fk = _uniq([x for x in [f'dc{day_of(t.get("closedAt"))}' if day_of(t.get('closedAt')) else '', *[f'db{d}' for d in back_days(t)],
                                *[f"o{t['bucket']}{d}" for d in (t['bucket'] == 'back' and back_days(t) or [day_of(t.get('at'))]) if d],
                                f"st:{st_of(t.get('stage'))}" if st_of(t.get('stage')) else ''] if x])
        if fk:
            why = ''
            if t.get('back'):
                why = ' · came back: ' + (f"own checks{' ' + t['backChecks'] if t.get('backChecks') else ''} failed" if t.get('why') == 'qa' else ('reopened' if t.get('why') else 'reason not recorded'))
            rows.append(f"<li data-fk='{e(' '.join(fk))}'>{h.task_a(t['id'])}<span class='chip ob-{tone[t['bucket']]}'>{e(bk[t['bucket']])}</span><span class=m>{e(', '.join(t.get('repos') or []) + why)}</span>{ck_of(t['id'])}</li>")
    for c in sorted([c for c in ck.values() if not c.get('done')], key=lambda c: -_fl(c.get('min'))):
        rows.append(f"<li data-fk='st:open'>{h.task_a(c.get('task'))}{tcm.format_cell(c, True)}</li>")
    lst = f"<div id=oc-tasks class='ftl uc'><p class=fclr hidden>Tasks: <b></b> <button type=button>Clear</button></p><ul class=otl>{''.join(rows)}</ul></div>"
    return f'{tiles}{day_card}{blocks or ""}{lst}'


# ---- page assets: verbatim (byte-equal pages)
# page CSS: muted sage palette, light / dark
PAGE_CSS = (
    ':root{--bg:#f4f7f4;--sf:#ffffff;--sf2:#eaefea;--fg:#1a221a;--mt:#5e6c5e;--ln:#d5dfd5;--sage:#647c64;--sage2:#79a86a;--act:#ce8f8a;--watch:#c4b06a;--slate:#5e7f8c;--plum:#8f7a98;--k2:#7f9a78;'
    '--k3:#a98a74;--k4:#a6aca2;--kcap:.6;--hmt:#1a221a;--pop:#ffffff;--sh:0 1px 3px rgba(26,34,26,.06),0 1px 2px rgba(26,34,26,.04)}[data-theme=dark]{--bg:#0c0c0c;--sf:#161b16;--sf2:#212a21;--fg:#d8dee9;'
    '--mt:#8a948a;--ln:#2e3a2e;--sage:#79a86a;--sage2:#9fd48c;--act:#dc9089;--watch:#e0ce8a;--slate:#7f9caa;--plum:#a993b0;--k2:#86a87a;--k3:#ab8f78;--k4:#7a8277;--kcap:.42;--hmt:#0c0c0c;--pop:#1b221b;'
    '--sh:0 4px 20px rgba(0,0,0,0.45)}@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0c0c0c;--sf:#161b16;--sf2:#212a21;--fg:#d8dee9;--mt:#8a948a;--ln:#2e3a2e;--sage:#79a86a;'
    '--sage2:#9fd48c;--act:#dc9089;--watch:#e0ce8a;--slate:#7f9caa;--plum:#a993b0;--k2:#86a87a;--k3:#ab8f78;--k4:#7a8277;--kcap:.42;--hmt:#0c0c0c;--pop:#1b221b;--sh:0 4px 20px rgba(0,0,0,0.45)}}'
    '*{box-sizing:border-box;scrollbar-width:none}::-webkit-scrollbar{display:none}html{touch-action:manipulation}.sc{overscroll-behavior:contain;-webkit-overflow-scrolling:touch;--u:0px;--d:0px;--l:0px;'
    '--r:0px;mask:linear-gradient(#0000,#000 var(--u),#000 calc(100% - var(--d)),#0000),linear-gradient(90deg,#0000,#000 var(--l),#000 calc(100% - var(--r)),#0000);mask-composite:intersect}.sc.u{--u:28px}'
    '.sc.d{--d:28px}.sc.l{--l:28px}.sc.r{--r:28px}.sc:focus-visible{outline:2px solid var(--sage);outline-offset:-2px}#tip{position:fixed;z-index:20;left:0;top:0;width:max-content;'
    'max-width:min(420px,calc(100vw - 16px));padding:9px 11px;border-radius:10px;background:var(--pop);color:var(--fg);border:1px solid var(--ln);'
    'box-shadow:0 10px 30px rgba(0,0,0,.22),0 2px 6px rgba(0,0,0,.1);font-size:12px;line-height:1.4;text-align:left;font-variant-numeric:tabular-nums;pointer-events:none;overflow:auto;'
    'overflow-wrap:break-word;overscroll-behavior:contain}#tip.pin{pointer-events:auto;border-color:color-mix(in srgb,var(--sage) 55%,var(--ln))}#tip.one{padding:5px 9px}#tip>*+*{margin-top:7px}'
    '#tip>.tp-px+*{margin-top:3px}#tip p{margin:0}#tip .tp-pt{display:flex;flex-wrap:wrap;align-items:baseline;gap:1px 8px}#tip .tp-pt b{font-size:12.5px;font-weight:650}#tip.one .tp-pt b{font-weight:500}'
    '#tip .tp-pt span{color:var(--mt);font-size:11.5px}#tip .tp-ps{display:grid;grid-template-columns:repeat(auto-fit,minmax(84px,1fr));gap:5px}'
    '#tip .tp-ps>div{background:color-mix(in srgb,var(--fg) 6%,transparent);border-radius:7px;padding:4px 8px;min-width:0}#tip .tp-ps b{display:block;font-size:15px;font-weight:620;line-height:1.25;'
    'white-space:nowrap}#tip .tp-ps b small{font-size:11px;color:var(--mt);font-weight:500}#tip .tp-ps span{display:block;font-size:10.5px;color:var(--mt)}#tip .tp-ps em{display:block;font-style:normal;'
    'font-size:10px;line-height:1.3;color:var(--mt);white-space:pre-line}#tip .tp-pm,#tip .tp-ph,#tip .tp-pmo{color:var(--mt);font-size:11px}#tip .tp-ph{border-top:1px solid var(--ln);padding-top:5px}'
    '#tip .tp-px{font-size:11px;font-weight:600;color:var(--mt)}#tip .tp-pb{display:flex;gap:1px;height:6px;border-radius:3px;overflow:hidden;background:var(--sf2)}#tip .tp-pb i{display:block;'
    'min-width:2px}#tip table{width:100%;border-collapse:collapse;font-size:11.5px}#tip th{font-size:10.5px;font-weight:600;text-transform:none;letter-spacing:0;color:var(--mt);padding:0 4px 2px;'
    'border-bottom:1px solid var(--ln)}#tip th:first-child{padding-left:0;text-align:left}#tip td{padding:1px 4px;border:0;overflow-wrap:normal;white-space:nowrap}#tip td:first-child{white-space:normal;overflow-wrap:anywhere;padding-left:0}#tip .n{text-align:right}'
    '#tip tr.tp-z td{opacity:.5}#tip tr.tp-tt td{font-weight:600;border-top:1px solid var(--ln)}#tip tr.tp-sub td:first-child{padding-left:28px}#tip tr.tp-sh td{color:var(--mt);font-weight:600}#tip tr.tp-sh td:first-child{padding-left:14px}#tip .tp-sw{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px}'
    '#tip ul{list-style:none;margin:0;padding:0;display:grid;gap:3px}#tip li{display:flex;gap:6px;align-items:baseline;min-width:0}#tip .tp-pl li:not(.tp-pc):not(.tp-pmo)::before{content:"";flex:none;'
    'width:4px;height:4px;border-radius:50%;background:var(--sage);transform:translateY(-2px)}#tip code{flex:1;min-width:0;font:11px/1.35 ui-monospace,Consolas,monospace;overflow-wrap:anywhere}'
    '#tip .tp-pk{flex:none;font-size:10px;font-weight:600;padding:0 5px;border-radius:4px;background:var(--sf2);color:var(--mt)}#tip .tp-pz{flex:none;margin-left:auto;font-weight:600;padding-left:6px}'
    '#tip .tp-pn i{flex:none;width:14px;height:14px;border-radius:50%;font:700 10px/14px sans-serif;text-align:center;font-style:normal;color:var(--pop);background:var(--watch)}'
    '#tip .tp-pn i.tp-in{background:var(--slate)}#tip dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:1px 10px;margin:0}#tip dt{color:var(--mt)}#tip dd{margin:0}'
    '.gs[tabindex]:focus-visible,.gc[tabindex]:focus-visible,.kst[tabindex]:focus-visible{outline:2px solid var(--sage);outline-offset:2px;border-radius:4px}.gs>.tp-kf{outline:2px solid var(--fg);'
    'outline-offset:-2px}#tip.wide{width:min(400px,calc(100vw - 16px))}.gs .tp-nf{font-size:0!important}'
    '#tip.tt{max-width:calc(100vw - 16px)}#tip.tt table{border-collapse:separate;border-spacing:2px}#tip.tt th{white-space:nowrap}#tip.tt td:is(:first-child,:last-child){font-weight:600}'
    '#tip.tt td+td{border-radius:3px}#tip.tt td small{font-weight:400}@media(min-width:700px){#tip.tt{max-width:min(900px,calc(100vw - 16px))}#tip.tt .tp-ph{width:0;min-width:100%}#tip.tt table{display:grid;border-spacing:0;gap:2px;'
    'grid-template-columns:fit-content(28ch) repeat(7,minmax(0,1fr)) max-content}#tip.tt :is(thead,tbody,tr){display:contents}#tip.tt tr>:first-child{grid-column:1}#tip.tt td+td:not(:last-child){white-space:normal;overflow-wrap:anywhere}#tip.tt :is(th,td){text-align:center}#tip.tt :is(th,td):first-child{text-align:left;'
    'padding-left:0;overflow-wrap:anywhere}#tip.tt :is(th,td):last-child{text-align:right}#tip.tt th:not(:last-child){margin-right:-2px}#tip.tt :is(th,td){padding:1px 4px}}'
    '@media(max-width:699px){#tip.tt thead,#tip.tt td:empty{display:none}#tip.tt tr{display:flex;flex-wrap:wrap;gap:2px 4px;padding:3px 0}#tip.tt td:first-child{flex:1 0 100%;overflow-wrap:anywhere}'
    '#tip.tt td[data-h]::before{content:attr(data-h) " ";font-weight:400}}body{margin:0;background:var(--bg);color:var(--fg);'
    'font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Inter",sans-serif;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}b{font-weight:600}.m,.sm{color:var(--mt)}'
    '.sm{font-size:11.5px;margin-top:2px}h3{font-size:11.5px;font-weight:600;color:var(--mt);text-transform:uppercase;letter-spacing:.06em;margin:12px 0 6px}header.top{position:sticky;top:0;z-index:5;'
    'display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;padding:6px 20px;background:color-mix(in srgb,var(--bg) 86%,transparent);backdrop-filter:blur(10px);border-bottom:1px solid var(--ln)}'
    '.brand{display:flex;align-items:center;gap:10px;font-weight:650;font-size:15px;letter-spacing:-.01em}.brand svg{width:26px;height:26px;flex:none}.sp{flex:1}'
    'input[type=search]{font:inherit;font-size:12.5px;color:var(--fg);background:var(--sf);border:1px solid var(--ln);border-radius:8px;padding:6px 10px;width:clamp(150px,18vw,260px);outline:none}'
    '.tb{display:flex;gap:8px}input[type=search]:focus{border-color:var(--sage)}input[type=search],button{min-height:40px}button{min-width:40px;justify-content:center;font:inherit;font-size:12px;'
    'color:var(--mt);background:var(--sf);border:1px solid var(--ln);border-radius:8px;padding:6px 10px;cursor:pointer;display:inline-flex;align-items:center}button:hover{color:var(--fg)}'
    'button[aria-pressed=true]{color:var(--sage2)}.chip{display:inline-flex;align-items:center;gap:5px;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:600;letter-spacing:.03em;'
    'background:var(--sf2);color:var(--mt);white-space:nowrap}.chip::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;opacity:.85}.chip.ok,.s-act{color:color-mix(in srgb,var(--sage2) 55%,var(--fg));'
    'background:color-mix(in srgb,var(--sage) 17%,transparent)}.chip.warn,.s-oth,.lv.WATCH{color:color-mix(in srgb,var(--watch) 55%,var(--fg));background:color-mix(in srgb,var(--watch) 16%,transparent)}'
    '.chip.bad,.s-stuck,.lv.ACT{color:color-mix(in srgb,var(--act) 55%,var(--fg));background:color-mix(in srgb,var(--act) 15%,transparent)}.s-fin{color:color-mix(in srgb,var(--slate) 55%,var(--fg));'
    'background:color-mix(in srgb,var(--slate) 14%,transparent)}.wrap{max-width:1800px;margin:0 auto;padding:10px 20px 24px}.cg{display:flex;flex-wrap:wrap;gap:var(--cgap,8px);align-items:flex-start}'
    '.cg>*{flex:1 1 max(min(100%,var(--cmin,200px)),calc((100% - (var(--cmax,99) - 1) * var(--cgap,8px)) / var(--cmax,99)));min-width:0;box-sizing:border-box}details.sec{background:var(--sf);'
    'border:1px solid var(--ln);border-radius:10px;box-shadow:var(--sh);margin-top:10px}.st .k{font-size:11px;color:var(--mt);text-transform:uppercase;letter-spacing:.07em;font-weight:600}'
    '.spark{display:block;width:100%;height:22px;margin-top:4px}.spark .l{fill:none;stroke:currentColor;stroke-width:1.6;vector-effect:non-scaling-stroke;stroke-linejoin:round}.spark .a{fill:currentColor;'
    'opacity:.12}.sage{color:color-mix(in srgb,var(--sage) 55%,var(--fg))}.act{color:color-mix(in srgb,var(--act) 55%,var(--fg))}.watch{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}'
    '.slate{color:color-mix(in srgb,var(--slate) 55%,var(--fg))}.sxb{max-height:clamp(150px,40dvh,480px);overflow-y:auto}.sxb{max-height:clamp(150px,30dvh,320px)}'
    '.fx table{table-layout:fixed;min-width:0}.fx th:last-child:nth-child(n+6){width:30%}tr.hl td{background:color-mix(in srgb,var(--sage) 12%,transparent)}.fx.sh th{width:auto!important}'
    '.sh .ago{white-space:nowrap}summary{list-style:none;cursor:pointer;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;padding:6px 12px;min-height:36px;user-select:none}'
    'summary::-webkit-details-marker{display:none}summary h2{margin:0;font-size:12px;font-weight:650;text-transform:uppercase;letter-spacing:.07em}summary::after{content:"";margin-left:auto;width:7px;'
    'height:7px;border-right:1.5px solid var(--mt);border-bottom:1.5px solid var(--mt);transform:rotate(45deg);transition:transform .15s}details:not([open])>summary::after{transform:rotate(-45deg)}'
    '.cnt{font-size:11.5px;color:var(--mt);font-variant-numeric:tabular-nums}.asof{font-size:11px;color:var(--mt);white-space:nowrap;margin-left:8px}#lvs.ok::before{content:"";width:6px;height:6px;'
    'border-radius:50%;background:var(--sage)}.bd{padding:0 12px 10px}details.sub{border:1px solid var(--ln);border-radius:8px;margin-top:8px;align-self:start}details.sub>summary{min-height:30px;'
    'padding:4px 10px}summary :is(h3,h4),.mfh h3{margin:0}.mfh{display:flex;gap:8px;align-items:baseline;margin:12px 0 6px}details.st.sub{padding:0}details.st.sub>.bd{padding:0 10px 8px}details.none>summary{cursor:default}details.none>summary::after{display:none}'
    'summary:focus-visible{outline:2px solid var(--sage);outline-offset:-2px;border-radius:8px}'
    '.lv.FIX{color:color-mix(in srgb,var(--sage) 55%,var(--fg));background:color-mix(in srgb,var(--sage) 15%,transparent)}'
    'summary .chip.lv{margin-left:2px}.tw:not(.all) tr.more{display:none}:is(.sa,.ga){margin:6px 0 2px;font:inherit;font-size:12px;background:var(--sf2);color:var(--fg);border:1px solid var(--ln);'
    'border-radius:6px;padding:2px 10px;cursor:pointer}.bar.sb3{display:inline-flex;gap:1px}.bar.sb3 i{border-radius:0}.bar i.mt{background:var(--mt)}.tm{color:var(--mt)}.dots{display:flex;flex-wrap:wrap;'
    'gap:3px;margin-top:6px}.dots i{width:8px;height:8px;border-radius:50%;border:1px solid var(--mt)}.dots i.on{background:var(--slate);border-color:var(--slate)}'
    ':is(td[data-k=Key],td[data-k=Context],td[data-k=Dir],td[data-k=Command]){font-family:ui-monospace,Consolas,monospace;font-size:11.5px}.fmas{display:grid;'
    'grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:8px;align-content:start;align-items:start}.fmas>.flag{margin:0}.ftr{margin:0;border:1px solid var(--ln);border-radius:8px;'
    'padding:6px 8px 4px;background:var(--sf);display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:6px;min-width:0;align-self:start}.fmas:not(.msn)>.ftr{order:9}'
    '.ftr figcaption{grid-column:1/-1;display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 8px;font-size:11px;color:var(--mt);margin-bottom:4px}.ftr figcaption b{font-weight:600;'
    'color:var(--fg)}.lgs{white-space:nowrap}.ftr .lcp{height:100px}.fty{display:flex;flex-direction:column;justify-content:space-between;font-size:10.5px;color:var(--mt);text-align:right;'
    'font-variant-numeric:tabular-nums}.ftr .ax{grid-column:2;margin-top:2px}.hold{list-style:none;margin:0;padding:0;display:grid;gap:4px}.hr{display:grid;grid-template-columns:minmax(90px,auto) auto minmax(0,1fr);'
    'gap:4px 10px;align-items:baseline;padding:4px 8px;font-size:12.5px;border-radius:6px;background:var(--sf2)}.hc{margin:6px 0 0;font-size:11.5px;color:var(--mt)}.hn{color:var(--mt);font-size:11.5px;'
    'white-space:nowrap}.hw{overflow-wrap:anywhere;color:var(--mt)}.ht a{color:inherit}code.cp{font:11px ui-monospace,Consolas,monospace;overflow-wrap:anywhere;cursor:copy;color:var(--fg)}'
    'code.cp.ok{color:var(--sage2)}@media(max-width:899px){.hr{grid-template-columns:minmax(0,auto) minmax(0,1fr)}.hr .hw{grid-column:1/-1}}.lgd{display:inline-block;width:14px;height:0;'
    'border-top:2px solid var(--c);vertical-align:middle;margin:0 3px 0 6px}.lgd.ds{border-top-style:dashed}.lgd.dd{border-top-style:dotted}.sh4{margin:6px 0 2px;font-size:12px;color:var(--mt)}'
    '.cmd>summary{cursor:pointer;overflow-wrap:anywhere;display:block;padding:0;min-height:0}.cmd>summary::after{content:none}.cmd>summary .cnt{white-space:nowrap}.cmdf{white-space:pre-wrap;'
    'overflow-wrap:anywhere;margin-top:4px;font-size:11.5px}.lc{display:flex;flex-wrap:wrap;gap:3px;margin-top:2px}.chip.ls{font-size:10.5px;padding:0 6px;background:var(--sf2);color:var(--mt)}'
    '.chip.k-build{color:color-mix(in srgb,var(--slate) 55%,var(--fg))}.chip.k-test{color:color-mix(in srgb,var(--plum) 55%,var(--fg))}.chip.k-kit{color:var(--mt)}.flag{border:1px solid var(--ln);'
    'border-left:3px solid var(--watch);border-radius:8px;padding:6px 10px}.flag.ACT{border-left-color:var(--act);background:color-mix(in srgb,var(--act) 5%,var(--sf))}.flag .h{display:flex;flex-wrap:wrap;'
    'gap:6px;align-items:center;font-size:12px;color:var(--mt)}.flag .w{margin:3px 0 2px;word-break:break-word}.flag .n{font-size:12.5px;color:var(--mt);word-break:break-word}.flag .n b{color:var(--sage2);'
    'margin-right:4px}.dot{opacity:.5}.info{list-style:none;margin:8px 0 0;padding:0;font-size:12.5px;color:var(--mt)}.info li{padding:2px 0 2px 14px;position:relative;word-break:break-word}'
    '.info li::before{content:"";position:absolute;left:2px;top:9px;width:5px;height:5px;border-radius:50%;background:var(--sage)}.empty{margin:0;padding:8px;text-align:center;color:var(--mt);'
    'border:1px dashed var(--ln);border-radius:8px;font-size:12.5px}.ax{display:flex;justify-content:space-between;gap:8px;font-size:11px;color:var(--mt);margin-top:4px}.tw{overflow-x:auto}'
    'table{width:100%;border-collapse:collapse;font-size:12.5px}th{text-align:left;font-weight:600;font-size:11px;color:var(--mt);text-transform:uppercase;letter-spacing:.06em;padding:4px 6px;'
    'border-bottom:1px solid var(--ln);overflow-wrap:break-word}td{padding:3px 6px;border-bottom:1px solid var(--ln);vertical-align:top;overflow-wrap:anywhere}tr:last-child td{border-bottom:0}'
    'tr.f:hover td{background:color-mix(in srgb,var(--sf2) 55%,transparent)}tr.gh th{background:var(--sf2);color:var(--fg);text-transform:none;letter-spacing:0;white-space:normal;font-size:12.5px;'
    'padding:4px 6px;border-radius:0}.gn0{font-weight:650}.gtg{all:unset;box-sizing:border-box;cursor:pointer;display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;width:100%}'
    '.gtg::before{content:"\\25B8";color:var(--mt);transition:transform .15s}tbody.grp:not(.cl) .gtg::before{transform:rotate(90deg)}.gtg:focus-visible{outline:2px solid var(--sage);outline-offset:2px;'
    'border-radius:4px}.gcn{font-size:11.5px;font-weight:500;color:var(--mt)}tbody.grp.cl>tr.f{display:none}.flq tbody.grp.cl>tr.f:not([hidden]){display:table-row}summary>.ga{margin:0 0 0 auto;'
    'min-height:28px}summary:has(>.ga)::after{margin-left:12px}html:not(.flq) table.ag:not(:has(tbody.grp:not(.cl)))>thead{display:none}.bar{display:inline-block;width:88px;height:6px;border-radius:3px;'
    'background:var(--sf2);overflow:hidden;vertical-align:middle;margin:0 6px 0 12px}.bar i{display:block;height:100%;border-radius:3px;background:var(--sage)}.bar i.watch{background:var(--watch)}'
    '.bar i.slate{background:var(--slate)}.bar i.act{background:var(--act)}.bar i.plum{background:var(--plum)}.bl{font-size:11.5px;color:var(--mt);font-weight:500}td .bar{margin-left:0;width:64px}'
    '.st{border:1px solid var(--ln);border-radius:8px;padding:6px 10px;min-width:0}.st .v{font-size:19px;font-weight:620;letter-spacing:-.01em;line-height:1.3}.st .v small{font-size:12px;color:var(--mt);'
    'font-weight:500}.st .w,.st .s{font-size:12px;color:var(--mt)}.st .s,.st .w,.st .v{overflow-wrap:anywhere}.st.warn{border-color:color-mix(in srgb,var(--watch) 50%,var(--ln))}'
    '.st.warn>.v,.dk.warn .v{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}.st.hot{border-color:color-mix(in srgb,var(--act) 50%,var(--ln))}'
    '.st.hot>.v,.dk.hot .v{color:color-mix(in srgb,var(--act) 55%,var(--fg))}.st.lo .v{font-size:16px}.dk .v{font-size:17px}.ci{border:1px solid var(--ln);border-radius:8px;padding:6px 10px;min-width:0}'
    '.ci .sm,.tn{overflow-wrap:anywhere}.ci .bar{display:block;width:100%;margin:4px 0 2px}.bl:empty{display:none}[hidden]{display:none!important}.spk{margin:4px 0 0}.spw{position:relative}'
    '.spk .spark{margin-top:0;height:40px}.ya{position:absolute;left:2px;font-size:10px;line-height:1;color:var(--mt);background:color-mix(in srgb,var(--sf) 70%,transparent);padding:0 2px;'
    'border-radius:2px}.ya.hi{top:0}.ya.lo{bottom:0}.nd{position:absolute;right:0;width:7px;height:7px;margin-bottom:-3.5px;border-radius:50%;background:currentColor}.spk figcaption,.mc{display:block;'
    'font-size:10.5px;line-height:1.3;color:var(--mt)}.spark .mk{stroke:var(--fg);stroke-width:1;stroke-dasharray:2 2;vector-effect:non-scaling-stroke}.mtr{display:flex;align-items:center;gap:8px;'
    'margin-top:3px}.mtr .mc{flex:none}.st .k small{text-transform:none;letter-spacing:0;font-weight:500}.mb{flex:1;position:relative;display:block;height:6px;border-radius:3px;background:var(--sf2)}'
    '.mb i{display:block;height:100%;border-radius:3px;background:var(--slate)}.mb i.act{background:var(--act)}.mb i.watch{background:var(--watch)}.mb .pk{position:absolute;top:-3px;width:2px;height:12px;'
    'margin-left:-1px;border-radius:1px;background:var(--fg)}.lt{display:flex;height:5px;margin-top:3px;border-radius:2px;overflow:hidden;background:var(--sf2)}.lt i{display:block}'
    '.lt .h0{background:var(--sage)}.lt .h1{background:var(--slate)}.lt .h2{background:var(--plum)}.lt .h3{background:var(--watch)}.lt .hx{background:none}.sbh{display:inline-flex;gap:1px;width:120px;'
    'height:8px;border-radius:4px;overflow:hidden;background:var(--sf2)}.sbh i.s-act{background:var(--sage)}.sbh i.s-oth{background:var(--watch)}.sbh i.s-stuck{background:var(--act)}'
    '.sbh i.s-fin{background:var(--slate)}.rch{display:flex;flex-wrap:wrap;gap:4px;margin:3px 0}.rch:empty{display:none}.rch .chip{white-space:normal;overflow-wrap:anywhere}.rh>*{color:var(--mt);'
    'font-size:10.5px}.dbr{margin:0}.dbr figcaption{font-size:10.5px;color:var(--mt)}.dbw,.dbx{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:3px;text-align:center}.dbw{height:46px;'
    'align-items:end;margin-top:4px}.dbc{display:flex;flex-direction:column;justify-content:flex-end;height:100%}.dbc i{min-height:1px;border-radius:2px 2px 0 0;background:var(--slate)}'
    '.dbc.on i{background:var(--act)}.dbc b{font-size:10px;line-height:12px}.dbc.z b{color:var(--mt);font-weight:500}.dbx{font-size:10px;color:var(--mt);border-top:1px solid var(--ln)}'
    '.dbx .x{color:var(--fg);font-weight:650}.fi{width:14px;height:14px;flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}'
    '@media(min-width:1340px){header.top{flex-wrap:nowrap;min-height:40px;padding:4px 16px}header.top :is(.brand,.tb){flex-wrap:nowrap;white-space:nowrap}}'
    '@media(min-width:1340px) and (max-width:1499px){header.top input[type=search]{width:96px}}@media(pointer:fine){header.top :is(input,button){min-height:30px}'
    'header.top .ib{min-width:30px;padding:4px 7px}}header.top input[type=search]{width:120px;transition:width .15s}header.top input[type=search]:focus{width:220px}.sb{display:flex;height:10px;'
    'border-radius:5px;overflow:hidden;background:var(--sf2);margin:2px 0 4px}.sb i{display:block;min-width:2px}h4{font-size:11.5px;font-weight:600;color:var(--mt);margin:0 0 4px}'
    '.sy{max-height:clamp(200px,42dvh,440px);overflow:auto}.sy>.tw{overflow:visible}.sy th{position:sticky;top:0;z-index:1;background:var(--sf)}.sy td{white-space:nowrap}'
    '.sy td:first-child{white-space:normal}td{font-variant-numeric:tabular-nums}.ru{border:1px solid var(--ln);border-radius:8px;margin:0 0 4px}.ru>summary{display:flex;flex-wrap:wrap;align-items:center;'
    'gap:2px 10px;padding:4px 10px;min-height:32px;background:var(--sf2);border-radius:8px;font-size:12.5px;cursor:pointer}.ru[open]>summary{border-radius:8px 8px 0 0}.ru>summary .bar{margin:0}'
    '.ru>.sy,.ru>.tw{padding:0 4px 4px}.ru>.rh{display:flex;flex-wrap:wrap;align-items:center;gap:2px 10px;padding:4px 10px;min-height:32px;background:var(--sf2);border-radius:8px;font-size:12.5px}'
    '.ru>.rh .bar{margin:0;background:var(--sf)}.rk{font-size:12px;color:var(--sage2);margin-left:auto}.rfl{list-style:none;margin:6px 0 0;padding:0}.rfl>li{display:flex;flex-wrap:wrap;align-items:center;'
    'gap:2px 10px;padding:3px 6px;border-bottom:1px solid var(--ln);font-size:12.5px}.rfl .tm{color:var(--mt);font-variant-numeric:tabular-nums}.rpg h1{font-size:18px;margin:4px 0 8px}.ocb{font:inherit;'
    'color:inherit;background:none;border:1px solid transparent;border-radius:6px;padding:1px 5px;cursor:pointer}.ocb b{margin-left:4px}.ocb[aria-pressed=true]{border-color:var(--sage);'
    'background:var(--sf2)}'
    '[data-ocf=pass] #sec-runs [data-oc]:not([data-oc~=pass]),[data-ocf=empty] #sec-runs [data-oc]:not([data-oc~=empty]),[data-ocf=fail] #sec-runs [data-oc]:not([data-oc~=fail]),[data-ocf=stopped] #sec-runs [data-oc]:not([data-oc~=stopped]),[data-ocf=running] #sec-runs [data-oc]:not([data-oc~=running]),[data-ocf=stuck] #sec-runs [data-oc]:not([data-oc~=stuck]),[data-ocf=wait] #sec-runs [data-oc]:not([data-oc~=wait]){display:none}'
    '.ocl{display:none;margin:2px 0 8px}'
    '[data-ocf=empty] .ocl[data-ocl=empty],[data-ocf=fail] .ocl[data-ocl=fail],[data-ocf=stopped] .ocl[data-ocl=stopped],[data-ocf=running] .ocl[data-ocl=running],[data-ocf=stuck] .ocl[data-ocl=stuck],[data-ocf=wait] .ocl[data-ocl=wait]{display:block}'
    # a pressed step card shows only its list: the section's other panels hide (owner 2026-12-09)
    '[data-ocf=empty] #sec-trends>.bd>:not(.tls):not(.ocl),[data-ocf=fail] #sec-trends>.bd>:not(.tls):not(.ocl),[data-ocf=stopped] #sec-trends>.bd>:not(.tls):not(.ocl),'
    '[data-ocf=running] #sec-trends>.bd>:not(.tls):not(.ocl),[data-ocf=stuck] #sec-trends>.bd>:not(.tls):not(.ocl),[data-ocf=wait] #sec-trends>.bd>:not(.tls):not(.ocl){display:none}'
    '.ug{display:grid;gap:8px;margin-top:8px;align-items:start;grid-template-columns:minmax(0,1fr)}.uc{padding:6px 10px;min-width:0}.ru>summary .bar{background:var(--sf)}'
    '@media(min-width:1100px){.ug{grid-template-columns:minmax(0,7fr) minmax(0,5fr)}.ur{grid-column:1/-1}}.lch{margin:4px 0 0}.lcp{position:relative}.lcp svg{position:absolute;inset:0;width:100%;'
    'height:100%;overflow:visible}.lcp ol{list-style:none;margin:0;padding:0;position:absolute;inset:0}svg .ar{stroke:none;fill:var(--c);opacity:.16}svg .ln{fill:none;stroke:var(--c);stroke-width:2;'
    'vector-effect:non-scaling-stroke;stroke-linejoin:round;stroke-linecap:round}.ln.dash{stroke-width:1.4;stroke-dasharray:5 3}.ln.dot{stroke-width:1.6;stroke-dasharray:1 3;opacity:1}'
    '.avg{stroke:var(--mt);stroke-width:1;stroke-dasharray:2 4;vector-effect:non-scaling-stroke}.t-sage{--c:var(--sage)}.t-slate{--c:var(--slate)}.t-act{--c:var(--act)}.t-watch{--c:var(--watch)}'
    '.t-plum{--c:var(--plum)}.lcp li{position:absolute;top:0;bottom:0;width:calc(100% / var(--n));transform:translateX(-50%);border-radius:6px}'
    '.lcp li:hover{background:color-mix(in srgb,var(--fg) 5%,transparent)}.dt{position:absolute;left:50%;width:7px;height:7px;margin:0 0 -3.5px -3.5px;border-radius:50%;background:var(--c);'
    'box-sizing:border-box}.dt.dash,.dt.dot{background:var(--sf);border:1.5px solid var(--c)}.lcp li.x .dt{width:11px;height:11px;margin:0 0 -5.5px -5.5px;'
    'box-shadow:0 0 0 3px color-mix(in srgb,var(--c) 28%,transparent)}.lcl{position:absolute;inset:0;pointer-events:none}.lcl b{position:absolute;transform:translate(-50%,-9px);display:flex;'
    'flex-direction:column;align-items:center;font-size:10.5px;font-weight:600;line-height:1.15;white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--fg)}.lcl b.x{color:var(--sage2)}'
    '.lcx{position:relative;height:16px;margin-top:3px;border-top:1px solid var(--ln);font-size:10.5px;color:var(--mt);font-variant-numeric:tabular-nums}.lcx span{position:absolute;top:2px;'
    'transform:translateX(-50%);white-space:nowrap}.lcx span.x{color:var(--fg);font-weight:650}.lk{font-style:normal;font-size:11px}.lk::before{content:"";display:inline-block;width:16px;height:0;'
    'border-top:2px solid var(--c);margin-right:5px;vertical-align:3px}.lk.dash::before{border-top-style:dashed}.lk.avg::before{border-top:1px dotted var(--mt)}.lcl b i{font-style:normal}'
    '.lcl b span:not(:first-child){font-size:10px;font-weight:500;color:var(--mt)}.lgb{display:flex;flex-wrap:wrap;gap:2px 6px;margin-top:4px}button.lgt{min-height:26px;min-width:0;padding:1px 6px;'
    'border-color:transparent;background:none}button.lgt[aria-pressed=false]{opacity:.45}button.lgt[aria-pressed=false] .lk{text-decoration:line-through}'
    '.lgw.h0 .s0,.lgw.h1 .s1,.lgw.h2 .s2,.lgw.h3 .s3,.lgw.h4 .s4{display:none}.lcp li{cursor:pointer}.lcp li[aria-pressed=true]{background:color-mix(in srgb,var(--sage) 18%,transparent)}'
    '.lcp li:focus-visible{outline:2px solid var(--sage);outline-offset:-2px}.fo{display:none!important}.ftl:not([data-fsel]){display:none}.fclr{margin:4px 0;font-size:12px;color:var(--mt)}'
    '.fclr b{color:var(--fg)}.fclr button{min-height:26px;padding:1px 8px;margin-left:6px}.ob-sage{background:color-mix(in srgb,var(--sage) 55%,var(--sf))}'
    '.ob-slate{background:color-mix(in srgb,var(--slate) 50%,var(--sf))}.ob-watch{background:color-mix(in srgb,var(--watch) 55%,var(--sf))}.ob-plum{background:color-mix(in srgb,var(--plum) 50%,var(--sf))}'
    '.ob-act{background:color-mix(in srgb,var(--act) 55%,var(--sf))}.ob-pale{background:color-mix(in srgb,var(--sage) 22%,var(--sf))}.ob-none{background:var(--sf2);box-shadow:inset 0 0 0 1px var(--ln)}'
    '.chip[class*=ob-]{color:var(--fg)}.otl{list-style:none;margin:4px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:3px 12px;font-size:12px}.otl li{display:flex;'
    'flex-wrap:wrap;gap:2px 8px;align-items:center}.tck{display:flex;flex:1 1 100%;flex-wrap:wrap;align-items:center;gap:2px 6px}.tck .bar{margin:0}.ftl{margin-top:8px}'
    '.xl{color:color-mix(in srgb,var(--slate) 60%,var(--fg));font-size:12px;text-decoration:none;overflow-wrap:anywhere}a.xl:hover{text-decoration:underline}.lks{display:inline-flex;flex-wrap:wrap;'
    'gap:2px 8px}.rpl{font-size:12.5px;margin:6px 0}.spt{width:100%;border-collapse:collapse;font-size:12.5px}.spt col.c0{width:22%}.spt col.cm{width:16%}.spt col.cs{width:110px}'
    'table.spt th{font-size:11px;font-weight:600;color:var(--mt);text-align:right;padding:3px 8px;border-bottom:1px solid var(--ln)}table.spt td{padding:3px 8px;text-align:right;'
    'font-variant-numeric:tabular-nums;border-top:1px solid var(--ln)}.spt tr :is(th,td):is(:first-child,:nth-child(4),:last-child){text-align:left}.spt tr :is(th,td):first-child{overflow-wrap:anywhere}'
    '.spt .bar{margin:0;width:56px}.sb.mix{margin:0;height:10px}.sb.mix i{background:var(--c);min-width:3px}.ocl i[class^=t-]{background:var(--c)}.spt tr.spr td:first-child{font-weight:600}'
    '.spt tr.sty td{border-top:0;color:var(--mt);font-size:12px}.spt tr.sty td:first-child{padding-left:22px}.spt tbody:not(.op) tr.sty{display:none}.spx{all:unset;cursor:pointer}'
    '.spx::before{content:"\\25B8  ";color:var(--mt)}.spx[aria-expanded=true]::before{content:"\\25BE  "}.spx:focus-visible{outline:2px solid var(--sage)}'
    '@media(max-width:640px){.spt :is(th,td):is(:nth-child(4),:nth-child(6)){display:none}}.rfl .gn0{overflow-wrap:anywhere;min-width:0}.mcol{display:grid;gap:var(--cgap,8px);min-width:0}'
    '.cg.mach{align-items:stretch}.mach>.st{display:flex;flex-direction:column}.mach>.st>:last-child{margin-top:auto}.gl{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:8px 20px;'
    'align-items:start}@media(max-width:900px){.gl{grid-template-columns:minmax(0,1fr)}}.gp{display:grid;gap:4px;margin-top:6px;min-width:0}.gp .s{overflow-wrap:anywhere}.gks{display:grid;'
    'grid-template-columns:max-content minmax(120px,1fr) repeat(6,max-content);gap:5px 12px;align-items:center;margin-top:6px;font-size:11.5px}.gk{display:contents}.gn{font-weight:600;white-space:nowrap}'
    '.gc{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.gc.z,.iv.z{color:color-mix(in srgb,var(--mt) 70%,var(--bg))}.iv.z .ic{color:inherit}.gk:not(.gh)>.gc .ic{display:none}'
    '.gc.nw,.gk:not(.gh)>.gc:nth-child(3):not(.z){color:var(--sage2);font-weight:650}.gk:not(.gh)>.gc:nth-child(4):not(.z){color:color-mix(in srgb,var(--watch) 55%,var(--fg));font-weight:650}'
    '.gh>*{color:var(--mt);font-size:10.5px;font-weight:600}.gh>.gc{display:inline-flex;justify-content:flex-end;align-items:center;gap:2px}.ic{width:13px;height:13px;flex:none;vertical-align:-2px;'
    'fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;color:var(--mt)}.ic.i-run{color:var(--sage2)}.ic.i-queue{color:color-mix(in srgb,var(--watch) 55%,var(--fg))}'
    '.ic.i-stuck{color:color-mix(in srgb,var(--act) 55%,var(--fg))}.iv{display:inline-flex;align-items:center;gap:3px;white-space:nowrap;margin-right:10px}.st .v .ic{width:15px;height:15px}'
    '.cnt .iv{margin-right:6px}.tn .iv{float:right;margin:0 0 0 8px;font-size:12px;color:var(--mt)}:is(.msn,.msm){display:grid!important;grid-template-columns:repeat(var(--mc),minmax(0,1fr));'
    'align-items:start}.msn{grid-auto-rows:1px;row-gap:0!important}:is(.msn,.msm)>*{align-self:start!important;margin:0}.msn>.msl{align-self:stretch!important;display:flex;flex-direction:column}'
    '.msl>:last-child{margin-top:auto}.msl>:is(.spk,.dbr,.lcf):last-child{flex:1 1 auto;display:flex;flex-direction:column;max-height:170px}.msl>.lcf:last-child>.lcp{flex:1;height:auto!important;'
    'min-height:40px}.msl>.spk:last-child>.spw{flex:1;min-height:40px}.msl>.spk:last-child .spark{position:absolute;inset:0;width:100%;height:100%}.msl>.dbr:last-child>.dbw{flex:1;height:auto;'
    'min-height:46px}details.lx>summary{display:inline;padding:0;min-height:0;cursor:pointer}details.lx>summary::after{content:" · full text";border:0;width:auto;height:auto;transform:none;margin:0;'
    'color:var(--sage2);font-size:11px}details.lx[open]>summary::after{content:" · less"}.lf{margin-top:3px;padding:4px 6px;border-radius:6px;background:var(--sf2);overflow-wrap:anywhere}.hm{display:grid;'
    'grid-template-columns:repeat(24,minmax(0,1fr));gap:2px;height:16px}.hm i{border-radius:2px;font-style:normal;font-weight:600;font-size:10px;line-height:16px;text-align:center;'
    'font-variant-numeric:tabular-nums;letter-spacing:-.03em;color:var(--fg);overflow:hidden;white-space:nowrap;background:color-mix(in srgb,var(--slate) var(--a),var(--sf2));cursor:default}'
    '.hm i.nw{box-shadow:inset 0 0 0 1.5px var(--sage2)}.hm i:hover{box-shadow:inset 0 0 0 1.5px var(--fg)}.hrs{display:grid;grid-template-columns:repeat(24,minmax(0,1fr));gap:2px}.hrs b{font-weight:500;'
    'white-space:nowrap}.hrs:not(.dy) b{min-width:max-content}.hrs b.nw{justify-self:end;color:var(--sage2)}.hk{font-size:10.5px;color:var(--mt);margin-top:4px}@media(max-width:699px){.gks{grid-template-columns:minmax(0,1fr)}.gk{display:grid;'
    'grid-template-columns:repeat(6,minmax(0,1fr));gap:2px 6px}.gk>.gn,.gk>.gs,.gk>.gs0{grid-column:1/-1}.gh>.gn,.gh>.gc{display:none}.gk:not(.gh)>.gc .ic{display:inline-block;margin-right:2px}}'
    '.uc .sy{max-height:clamp(200px,36dvh,360px)}.uc .tw>table:not(.ag){min-width:0}.uc :is(th,td){padding:3px 4px}.uc td{overflow-wrap:normal}.us td:first-child{overflow-wrap:anywhere}'
    ':is(.uc,.us) .sy td,.us td{white-space:normal}.sty td:first-child{overflow-wrap:anywhere}'
    '@media(min-width:641px){.sty :is(th,td):not(:first-child),.us :is(th,td):nth-child(n+2):nth-child(-n+4),.rst :is(th,td):nth-child(n+4):nth-child(-n+6){text-align:right}}'
    '.tw>table:not(.ag){min-width:520px}@media(max-width:640px){.ag .tm{display:none}.ag .ago{white-space:nowrap}.wrap{padding:8px}header.top{padding:6px 10px;position:static}.hs{display:none}'
    '.tb{width:100%}input[type=search]{flex:1;width:auto}.tw>table:not(.ag){min-width:0}.tw>table:not(.ag) tr:first-child:has(th){display:none}'
    '.tw>table:not(.ag),.tw>table:not(.ag) :is(tbody,tr,td){display:block;width:auto}.tw>table:not(.ag) tr{border-bottom:1px solid var(--ln);padding:4px 0}.tw>table:not(.ag) tr{display:flex;flex-wrap:wrap}'
    '.tw>table:not(.ag) td{border:0;padding:1px 8px;display:block;flex:1 1 40%;min-width:0;text-align:left!important}.tw>table:not(.ag) td::before{content:attr(data-k);display:block;color:var(--mt);'
    'font-size:10.5px;text-transform:uppercase;letter-spacing:.06em}.tw .lo{display:none!important}.tw>table.tun td:empty{display:none}}'
)

# the "Test screens" section and its player (screens.js); colours: the page's own variables
SCREENS_CSS = (
    '.tvg{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,250px),1fr));gap:8px}.tvg:empty{display:none}.tvn{margin:0 0 6px}.tvn.empty{margin:0}'
    '.tvt{font:inherit;color:inherit;text-align:left;cursor:pointer;display:flex;flex-direction:column;align-items:stretch;justify-content:flex-start;gap:3px;min-width:0;padding:6px;border:1px solid var(--ln);border-radius:8px;background:var(--sf)}'
    '.tvt:hover{border-color:var(--sage)}:is(.tvt,.tvpi,.tvpb):focus-visible{outline:2px solid var(--sage);outline-offset:2px}.tvv,.tvps{position:relative;display:block;overflow:hidden;border-radius:6px;background:var(--sf2)}'
    '.tvv{aspect-ratio:16/10;width:100%}:is(.tvv,.tvps) canvas{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}'
    '.tvs{position:absolute;inset:0;display:grid;place-items:center;padding:12px;text-align:center;font-size:12.5px;color:var(--mt)}.tvs:empty{display:none}'
    '.off canvas,canvas.dim{opacity:.25}.off .tvs,.dim+.tvs{color:var(--fg)}.tvs.low{inset:auto 0 0;background:color-mix(in srgb,var(--sf) 88%,transparent);color:var(--fg)}'
    '.tvh{display:flex;align-items:center;justify-content:space-between;gap:8px;min-width:0}.tvh b{font-weight:620;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tvh .chip{flex:none}'
    '.tvw{font-size:12px;min-height:1.4em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tvp .m,.tvw.m{color:var(--mt);font-variant-numeric:tabular-nums}'
    '.tvb{display:flex;gap:2px;height:5px;border-radius:3px;overflow:hidden;background:var(--sf2)}.tvb i{flex:0 1 18px;background:var(--slate)}:is(.tvb,.tvpg) i.ok{background:var(--sage)}'
    ':is(.tvb,.tvpg) i.bad{background:var(--act)}:is(.tvb,.tvpg) i.warn{background:var(--watch)}'
    '.tvp{width:min(1320px,96vw);max-width:none;max-height:96dvh;padding:0;border:1px solid var(--ln);border-radius:12px;background:var(--pop);color:var(--fg);box-shadow:var(--sh);overflow:auto}'
    '.tvp::backdrop{background:rgba(0,0,0,.55)}.tvp:focus{outline:0}.tvph{display:flex;align-items:center;gap:10px;padding:8px 12px;border-bottom:1px solid var(--ln)}'
    '.tvph .m{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12.5px}.tvph>b{white-space:nowrap}'
    '.tvpy{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:12px;padding:12px}.tvpm{min-width:0}.tvps{width:100%;aspect-ratio:16/10;max-height:calc(96dvh - 210px)}'
    '.tvpb{position:relative;height:28px;margin-top:8px;cursor:pointer;touch-action:none;border-radius:6px}.tvpg{position:absolute;inset:8px 0;border-radius:4px;background:var(--sf2);overflow:hidden}'
    '.tvpg i{position:absolute;top:0;bottom:0}.tvpg .rec{background:color-mix(in srgb,var(--slate) 38%,transparent)}.tvpg .ck{top:6px;background:var(--slate);border-right:1px solid var(--pop)}'
    '.tvpg .pg{width:1px;background:var(--fg);opacity:.35}.tvpk{position:absolute;top:2px;bottom:2px;width:4px;margin-left:-2px;border-radius:2px;background:var(--fg)}'
    '.tvpt{display:flex;justify-content:space-between;font-size:11.5px;margin-top:2px}.tvpt b{color:var(--fg);font-weight:620}'
    '.tvpc{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:6px}.tvpc :is(button,select){min-height:32px;margin:0}.tvpc select{font:inherit;color:inherit;background:var(--sf2);border:1px solid var(--ln);'
    'border-radius:8px;padding:2px 6px}.tvlv{font:inherit;font-weight:620;color:var(--mt);background:none;border:1px solid var(--ln);border-radius:8px;padding:2px 12px;cursor:pointer}'
    '.tvlv[aria-pressed=true]{color:var(--sage2);border-color:var(--sage)}.tvlv:disabled{opacity:.45;cursor:default}.tvpc .ga{margin-left:auto}'
    '.tvpl{min-width:0;display:flex;flex-direction:column;gap:6px;max-height:calc(96dvh - 80px)}.tvpu{font-size:12.5px}.tvpl .ga{align-self:flex-start;margin:0}.tvpo{overflow:auto;display:flex;flex-direction:column;gap:4px}'
    '.tvpi{font:inherit;color:inherit;text-align:left;cursor:pointer;flex:none;display:block;min-height:0;background:none;border:1px solid var(--ln);border-radius:8px;padding:5px 8px;font-size:12.5px}.tvpi:hover,.tvpi.on{background:var(--sf2)}'
    '.tvpi.on{border-color:var(--sage)}.tvpi .tvh{flex-wrap:wrap;gap:2px 8px}.tvpi .tvh b{white-space:normal}.tvpi .m{font-size:11.5px}@media(max-width:860px){.tvpy{grid-template-columns:minmax(0,1fr);padding:8px}.tvpl{max-height:none}}'
)


# "Running now" (thoughts.js): a row per agent, its panel (the frame and the lists of the player above), the finished ones
THOUGHTS_CSS = (
    '.thr{display:grid;grid-template-columns:minmax(200px,300px) minmax(0,1fr) 128px;gap:4px 20px;width:100%;padding:12px 8px;margin:0 -8px;box-sizing:content-box;border-top:1px solid var(--ln);border-radius:8px;cursor:pointer}'
    '.thl .rgh{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 12px;margin-top:8px;padding:8px 0;border-top:1px solid var(--ln)}.thl .rgh>*{border-top:0;padding-top:0}.thl>.rgg:first-child>.rgh{margin-top:0;border-top-color:transparent}.thl .rgh+.thr{border-top-color:transparent;padding-top:4px}'
    '.thl .rr>.gn{flex:1;max-width:none;font-size:14px;gap:2px 10px}.thl .rr>.gn>small{flex:0 1 auto;color:var(--mt);font-size:12px;font-weight:400;font-variant-numeric:tabular-nums}.thl .rgg .rgg>.thr{width:auto;margin-left:16px}'
    '.thx{flex:1 0 100%;min-width:0;margin:0;padding-left:calc(var(--lv)*12px + 14px)!important;color:var(--mt);font-size:13px;line-height:1.5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.thl .rgg:not(.cl)>.rgh>.thx{display:none}'
    '.thl .rgg.cl>.thr{display:none}.thr:hover{background:color-mix(in srgb,var(--sf2) 45%,transparent)}:is(.thr,.thf):focus-visible{outline:2px solid var(--sage);outline-offset:-2px}'
    '.tha{min-width:0}.tha b{display:block;font-weight:620;font-size:14px;line-height:1.35;overflow-wrap:anywhere}.tha small{display:block;margin:2px 0 0;color:var(--mt);font-size:12px;overflow-wrap:anywhere}.tha .chip{margin-top:6px}'
    '.thw{min-width:0;max-width:130ch}.thm{margin:0;font-size:15px;line-height:1.5;color:var(--fg);overflow-wrap:anywhere}'
    '.thm.no{color:var(--mt);font-size:13px}.tho{margin:6px 0 0;padding:0;list-style:none}.tho li{font-size:12.5px;line-height:1.55;color:var(--mt);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tho li+li{opacity:.92}'
    '.tht{text-align:right;font-size:12.5px;color:var(--mt);font-variant-numeric:tabular-nums}.tht b{display:block;font-weight:600;color:var(--fg)}.thg{display:block;white-space:nowrap}.thg::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--sage);margin-right:6px;vertical-align:1px}'
    '.thl,.thd{margin:0 -8px;padding:0 8px}.old :is(.thl,.thd){opacity:.45}.thn{margin:0 0 6px}.thn.warn{color:var(--watch)}.thd>.m{margin:6px 0 0}.thf{display:grid;grid-template-columns:82px minmax(200px,300px) minmax(0,1fr) 128px;align-items:center;gap:20px;padding:5px 8px;margin:0 -8px;border-top:1px solid var(--ln);font-size:13px;cursor:pointer;border-radius:6px}'
    '.thf:hover{background:color-mix(in srgb,var(--sf2) 45%,transparent)}.thf b{font-weight:600}.thf>*{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.thf>.chip{justify-self:start}.thf>:nth-child(3){color:var(--mt)}.thf>:last-child{text-align:right;color:var(--mt);font-variant-numeric:tabular-nums}'
    '.thh{flex:none;width:220px;height:14px;align-self:center;grid-template-columns:repeat(var(--n),minmax(0,1fr))}.thh i{background:color-mix(in srgb,var(--sage) var(--a),var(--sf2))}.thh i.na{background:none;box-shadow:inset 0 0 0 1px var(--ln)}'
    '.the{grid-template-columns:repeat(auto-fill,18px);height:auto;margin:2px 0 8px;gap:3px}.the i{height:18px;line-height:18px;font-size:11px;background:color-mix(in srgb,var(--sage) 45%,var(--sf))}.the i.found{background:color-mix(in srgb,var(--watch) 45%,var(--sf))}.the i:is(.failed,.stopped){background:color-mix(in srgb,var(--act) 45%,var(--sf))}.the i:is(.blocked,.waited){background:color-mix(in srgb,var(--watch) 45%,var(--sf))}'
    '.thl .chip.ths{margin:0 6px 0 0}.thl .rgh>.thh+.tht{min-width:92px}.tht>.chip{margin:0 0 3px}:is(.thh,.the):focus-visible{outline:2px solid var(--sage);outline-offset:2px}:is(.thh,.the) i.tp-kf{box-shadow:inset 0 0 0 1.5px var(--fg)}'
    '.flq .thx{display:none}.the i.dm{opacity:.28}.thh i.dm{opacity:.3}.thh i.mt{box-shadow:inset 0 -3px 0 var(--fg)}.thq{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;font-size:12.5px;color:var(--mt);overflow-wrap:anywhere}.thq>span{min-width:0}.tho2{display:none}:root:has(.tabs1 .nh:not([hidden])) .thq.empty>.tho2{display:inline}'
    '.thq.empty{justify-content:center}.thq .ga{margin:0;min-height:28px}div.thq:has(>.ga:not([hidden])){margin:8px 0 10px}p.thq{margin:0 0 8px}[data-tab=now] #nm{display:none!important}'
    '.thp{width:min(820px,94vw)}.thp .tvph{align-items:flex-start}.thp .tvph>div{flex:1;min-width:0}.thp .tvph b{font-size:15px}.thp .tvph small{display:block;color:var(--mt);font-size:12px}.thb{padding:12px 16px 18px}.thb p{margin:0 0 8px;font-size:13.5px;line-height:1.5;overflow-wrap:anywhere}'
    '.thk{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.thk:empty{display:none}.thz{list-style:none;margin:12px 0 0;padding:0}.thz li{display:grid;grid-template-columns:64px minmax(0,1fr);gap:12px;padding:8px 0;border-top:1px solid var(--ln);font-size:13.5px;line-height:1.5;overflow-wrap:anywhere}'
    '.thz time{color:var(--mt);font-size:12px;font-variant-numeric:tabular-nums;line-height:20px}@media(prefers-reduced-motion:no-preference){.thi{animation:thi .7s ease-out}.thg::before{animation:thb 2.4s ease-in-out infinite}@keyframes thi{from{opacity:0;transform:translateY(-4px)}}@keyframes thb{50%{opacity:.3}}}'
    '@media(max-width:860px){.thr{grid-template-columns:minmax(0,1fr) auto;gap:8px 12px}.thw{grid-column:1/-1;order:3}.tht b+span{display:block}.thf{grid-template-columns:auto minmax(0,1fr) auto;gap:2px 10px}.thf>:nth-child(3){grid-column:1/-1;order:3;white-space:normal}.thf>:nth-child(3):empty{display:none}.thl .rgh>.thh+.tht{min-width:0}.thl .rgh>.thh{flex:1 0 100%;order:1;height:22px;margin-top:4px}.thl .rgh>.thx{order:2}.the{grid-template-columns:repeat(auto-fill,26px)}.the i{height:26px;line-height:26px}}'
)


def client_js(name):
    """The page JS of a section the page draws itself (screens.js, thoughts.js), without its header lines."""
    with open(osp.join(osp.dirname(__file__), f'{name}.js'), encoding='utf-8') as fh:
        return re.sub(r'\A(//[^\n]*\n)+', '', fh.read()).rstrip('\n')


# page JS: age chip, folds, filter, masonry, uiChecks, settings tiles
PAGE_JS = (
    "(function(){var d=document,L=localStorage,S=sessionStorage,r=d.documentElement,kt=window.KC_TAB,a=d.getElementById('age'),t=new Date(a.dataset.at),n=+a.dataset.next||15,nx=d.getElementById('nx'),same=S.getItem('kc-at')==a.dataset.at;"
    "S.setItem('kc-at',a.dataset.at);function ag(m){return m<1?'now':m<60?m+' min':m<1440?Math.floor(m/60)+' h '+m%60+' min':Math.floor(m/1440)+' d'}"
    'function u(){var w=Date.now(),t=new Date(a.dataset.at),n=+a.dataset.next||15,m=Math.round((w-t)/6e4),o=Math.round((t-w)/6e4+(+nx.dataset.dn||n));'
    "h='updated '+(m<1?'just now':m<60?m+' min ago':m<2880?Math.round(m/60)+' h ago':Math.round(m/1440)+' d ago');a.textContent=m>2*n?h:'live';a.className='chip '+(m>4*n?'bad':m>2*n?'warn':'ok');"
    "a.title=h.charAt(0).toUpperCase()+h.slice(1)+' · next update '+nx.dataset.due+' ('+(o>0?'in '+ag(o):(same?'waiting for it':'due now')+(o<0?', overdue '+ag(-o):''))+')'+nx.dataset.tail+' · '+nx.dataset.tz;"
    "d.querySelectorAll('.ago').forEach(function(e){e.textContent=ag(Math.max(0,Math.round((w-new Date(e.dataset.t))/6e4)))})}window.kcU=u;u();"
    "setInterval(u,1e4);d.getElementById('tt').onclick=function(){var k=r.dataset.theme?r.dataset.theme=='dark':matchMedia('(prefers-color-scheme: dark)').matches;r.dataset.theme=k?'light':'dark';"
    "L.setItem('kc-theme',r.dataset.theme)};var ar=d.getElementById('ar'),on=L.getItem('kc-ar')!=='0';window.kcAr=function(){return on};window.kcKeep=function(){var p={};"
    "d.querySelectorAll('details.sec').forEach(function(s){s.querySelectorAll(SC).forEach(function(e,i){if(e.scrollTop||e.scrollLeft)p[s.id+i]=[e.scrollTop,e.scrollLeft]})});"
    "S.setItem('kc-sp',JSON.stringify(p));S.setItem('kc-y',KC_TAB==kt?scrollY:S.getItem('kc-y-'+KC_TAB)||0)};function sa(){ar.setAttribute('aria-pressed',on);ar.title=on?'Auto-refresh on each new sweep':'Auto-refresh off';"
    "ar.setAttribute('aria-label',ar.title)}ar.onclick=function(){on=!on;L.setItem('kc-ar',on?'1':'0');sa()};sa();function jp(k,f){try{return JSON.parse(L.getItem(k))||f}catch(e){return f}}"
    "var op=jp('kc-open',{}),SG='.one>details.top';"
    "d.querySelectorAll('details.sec').forEach(function(s){if(s.matches('.none,'+SG)){s.querySelector(':scope>summary').addEventListener('click',function(x){x.preventDefault()});return}"
    "if(s.id in op)s.open=op[s.id];s.querySelector(':scope>summary').addEventListener('click',function(){setTimeout(function(){delete s.dataset.fo;var o=jp('kc-open',{});o[s.id]=s.open;"
    "try{L.setItem('kc-open',JSON.stringify(o))}catch(e){}})})});function xs(o){var m=jp('kc-open',{});d.querySelectorAll('details.sec:not(.none,'+SG+')').forEach(function(s){s.open=o;m[s.id]=o});"
    "try{L.setItem('kc-open',JSON.stringify(m))}catch(e){}}[['xa',true],['xc',false]].forEach(function(b){var e=d.getElementById(b[0]);if(e)e.onclick=function(){xs(b[1])}});"
    "var q=d.getElementById('q'),nm=d.getElementById('nm'),AL=jp('kc-all',[]);function tk(t){var s=t.closest('details'),h=s&&s.querySelector(':scope>summary>:first-child'),r=t.querySelector('tr');"
    "return(h?h.textContent:'')+':'+(r?r.textContent:'')}function sa0(){d.querySelectorAll('.tw').forEach(function(t){var b=t.querySelector(':scope>.sa');if(!b)return;"
    "var on=!!q.value||AL.indexOf(tk(t))>=0;t.classList.toggle('all',on);b.textContent=on?'Show fewer':'Show all ('+b.dataset.n+')'})}d.addEventListener('click',function(x){var b=x.target.closest('.sa');"
    "if(!b)return;var k=tk(b.parentNode),i=AL.indexOf(k);if(i>=0)AL.splice(i,1);else AL.push(k);L.setItem('kc-all',JSON.stringify(AL));sa0();ca()});"
    "function tx(x){var s=x.textContent+' '+(x.dataset.q||'');x.querySelectorAll('svg title').forEach(function(t){s=s.replace(t.textContent,'')});"
    "return s.toLowerCase()}function fl(){var v=q.value.toLowerCase();S.setItem('kc-q',q.value);d.documentElement.classList.toggle('flq',!!v);"
    "d.querySelectorAll('.f').forEach(function(x){x.hidden=!!v&&tx(x).indexOf(v)<0});d.querySelectorAll('tbody.grp').forEach(function(g){g.hidden=!g.querySelector('tr.f:not([hidden])')});"
    "d.querySelectorAll('details.lx').forEach(function(x){if(v&&tx(x).indexOf(v)>=0){if(!x.open){x.open=true;x.dataset.fo=1}}else if(!v&&x.dataset.fo){x.open=false;delete x.dataset.fo}});"
    "d.querySelectorAll('details.sec').forEach(function(s){if(v){if(!s.open&&s.querySelector('.f:not([hidden])')){s.open=true;s.dataset.fo=1}}else if(s.dataset.fo){s.open=false;delete s.dataset.fo}});"
    "nm.hidden=!v||!!d.querySelector('.f:not([hidden])');sa0()}q.oninput=fl;sa0();q.value=S.getItem('kc-q')||'';if(q.value)fl();"
    "d.addEventListener('keydown',function(x){if(x.key=='/'&&!x.target.closest('input,textarea,select,[contenteditable]')){x.preventDefault();q.focus()}});var SC='.bd,.info,.tw,.sy,.sxb';"
    "function cu(e){var v=e.scrollHeight>e.clientHeight+1,h=e.scrollWidth>e.clientWidth+1,c=e.classList,o=v||h;c.toggle('sc',o);if(o)e.tabIndex=0;else e.removeAttribute('tabindex');"
    "c.toggle('u',v&&e.scrollTop>1);c.toggle('d',v&&e.scrollTop+e.clientHeight<e.scrollHeight-1);c.toggle('l',h&&e.scrollLeft>1);c.toggle('r',h&&e.scrollLeft+e.clientWidth<e.scrollWidth-1)}"
    "function ca(){d.querySelectorAll(SC).forEach(cu)}ca();addEventListener('resize',ca);d.addEventListener('toggle',ca,true);q.addEventListener('input',ca);"
    "function pk(g,it,n,gp){g.style.setProperty('--mc',n);g.classList.add('msm');var hs=it.map(function(c){return c.getBoundingClientRect().height}),tp=[],pl=[],i;g.classList.remove('msm');for(i=0;i<n;"
    "i++)tp.push(0);it.forEach(function(c,j){var h=Math.ceil(hs[j]+gp),k=c.hasAttribute('data-end')&&!tp[n-1]?n-1:tp.indexOf(Math.min.apply(0,tp));pl.push([k,tp[k],h]);tp[k]+=h});"
    "var L=it.length,hh=hs.map(function(x){return Math.ceil(x+gp)}),nz=Math.pow(n,L);if(nz<=20000&&!it.some(function(c){return c.hasAttribute('data-end')}"
    ')){var bm=Math.max.apply(0,tp),ba=null,a=[],t2=[],z,y;for(z=1;z<nz;z++){y=z;for(i=0;i<L;i++){a[i]=y%n;y=Math.floor(y/n)}for(i=0;i<n;i++)t2[i]=0;for(i=0;i<L;i++)t2[a[i]]+=hh[i];'
    'var m2=Math.max.apply(0,t2);if(m2<bm-1&&Math.min.apply(0,t2)>0){bm=m2;ba=a.slice()}}if(ba){for(i=0;i<n;i++)tp[i]=0;pl=[];for(i=0;i<L;i++){pl.push([ba[i],tp[ba[i]],hh[i]]);tp[ba[i]]+=hh[i]}}}'
    'var mh=Math.max.apply(0,tp),em=0;tp.forEach(function(t){em+=(mh-t)*(g.clientWidth-(n-1)*gp)/n});return{n:n,pl:pl,tp:tp,mh:mh,em:em}}'
    "function ms(){[].slice.call(d.querySelectorAll('[data-mas]')).reverse().forEach(function(g){var it=[].filter.call(g.children,function(c){return!c.hidden});g.classList.remove('msn','msm');"
    "it.forEach(function(c){c.style.gridColumn=c.style.gridRow=c.style.marginBottom='';c.classList.remove('msl');c.removeAttribute('data-short')});if(!g.clientWidth||it.length<2)return;"
    "var cs=getComputedStyle(g),gp=parseFloat(cs.columnGap)||8,st=g.getAttribute('style')||'',mn=parseFloat((st.match(/--cmin:\\s*([\\d.]+)/)||[])[1])||200,mx=parseInt((st.match(/--cmax:\\s*(\\d+)/)||[])[1])||99,n=Math.max(1,Math.min(mx,it.length,Math.floor((g.clientWidth+gp)/(mn+gp))));"
    "if(n<2)return;var fill=g.hasAttribute('data-fill'),b=pk(g,it,n,gp);if(fill)for(var m=n-1;m>=Math.max(2,n-2);m--){var r=pk(g,it,m,gp);if(r.em<b.em*0.8)b=r}g.style.setProperty('--mc',b.n);"
    "g.classList.add('msn');var la={};it.forEach(function(c,j){var p=b.pl[j];c.style.gridColumn=p[0]+1;c.style.gridRow=(p[1]+1)+' / span '+p[2];(la[p[0]]=la[p[0]]||[]).push(j)});"
    "if(fill)Object.keys(la).forEach(function(k){var js=la[k],ex=b.mh-b.tp[k],t=js[js.length-1],sh=0;js.forEach(function(j){var l=it[j].lastElementChild;if(l&&l.matches('.spk,.dbr,.lcf'))t=j});"
    "var lg=it[t].lastElementChild,e0=ex;ex=lg&&lg.matches('.spk,.dbr,.lcf')?Math.max(0,Math.min(ex,Math.floor(160-lg.getBoundingClientRect().height))):0;"
    "if(ex<e0)it[js[js.length-1]].setAttribute('data-short','');js.forEach(function(j){var c=it[j],p=b.pl[j];if(j==t&&ex>0){c.style.gridRow=(p[1]+1)+' / span '+(p[2]+ex);c.style.marginBottom=gp+'px';"
    "c.classList.add('msl');sh=ex}else if(sh)c.style.gridRow=(p[1]+1+sh)+' / span '+p[2]})})})}ms();ms();addEventListener('resize',ms);d.addEventListener('toggle',ms,true);q.addEventListener('input',ms);"
    "window.uiChecks=function(){var o=[],h=d.querySelector('header.top');"
    "if(innerWidth>=1340&&h.offsetHeight>48)o.push({el:'header.top',why:'header '+h.offsetHeight+' px tall: one row at desktop width',text:''});"
    "d.querySelectorAll('.bar,.mb,.sb,.lt,.sbh,svg.spark').forEach(function(b){var n=b.nextElementSibling;"
    "if(b.getClientRects().length&&!(b.getAttribute('aria-label')||b.getAttribute('title')||n&&n.textContent.trim()))o.push({el:b.getAttribute('class'),why:'a bar without a text label',text:''})});"
    "if(innerWidth>=1100)d.querySelectorAll('[data-row]').forEach(function(w){var hs=[].map.call(w.children,function(c){return c.getBoundingClientRect().height}).filter(function(h){return h>0}"
    "),g=hs.length>1?Math.max.apply(0,hs)-Math.min.apply(0,hs):0;if(g>48)o.push({el:w.className,why:'sibling heights differ by '+Math.round(g)+' px (max 48)',text:''})});"
    "d.querySelectorAll('[data-mas]').forEach(function(g){var it=[].filter.call(g.children,function(c){return c.getClientRects().length}).map(function(c){var r=c.getBoundingClientRect();"
    'return{l:Math.round(r.left),t:r.top,b:r.bottom}}),ls=[],g0=g.getBoundingClientRect().top;it.forEach(function(x){if(ls.indexOf(x.l)<0)ls.push(x.l)});if(ls.length<2)return;'
    'it.forEach(function(x){ls.forEach(function(l){if(l==x.l)return;var bt=g0;it.forEach(function(y){if(y.l==l&&y.t<x.t-1)bt=Math.max(bt,y.b)});'
    "if(x.t-bt>48)o.push({el:g.className,why:'a card starts '+Math.round(x.t-bt)+' px below free space in another column (max 48): pack the grid',text:''})})})});"
    "d.querySelectorAll('[data-fill].msn').forEach(function(g){var bt={},sk={};[].forEach.call(g.children,function(c){if(!c.getClientRects().length)return;"
    "var r=c.getBoundingClientRect(),l=Math.round(r.left);bt[l]=Math.max(bt[l]||0,r.bottom);if(c.hasAttribute('data-short'))sk[l]=1});var v=Object.keys(bt).filter(function(k){return!sk[k]}"
    ').map(function(k){return bt[k]}),df=v.length>1?Math.round(Math.max.apply(0,v)-Math.min.apply(0,v)):0;'
    "if(df>48)o.push({el:g.className,why:'tile columns end '+df+' px apart (max 48): the last tile of each column stretches',text:''})});"
    "d.querySelectorAll('.msl').forEach(function(c){var l=c.lastElementChild,p=l&&l.previousElementSibling;while(p&&!p.getClientRects().length)p=p.previousElementSibling;"
    'if(!p||!c.getClientRects().length)return;var lr=l.getBoundingClientRect(),gp=Math.round(lr.top-p.getBoundingClientRect().bottom);'
    "if(gp>48||lr.height>175)o.push({el:c.className,why:'a stretched tile: '+(gp>48?gp+' px empty above its graph (max 48)':'graph '+Math.round(lr.height)+' px tall (max 175)'),text:(c.firstElementChild||c).textContent.slice(0,40)}"
    ")});d.querySelectorAll('.ug,[data-mas].msn:not([data-fill])').forEach(function(g){var bt={};[].forEach.call(g.children,function(c){if(!c.getClientRects().length)return;"
    'var r=c.getBoundingClientRect(),l=Math.round(r.left);bt[l]=Math.max(bt[l]||0,r.bottom)});var v=Object.keys(bt).map(function(k){return bt[k]}'
    "),df=v.length>1?Math.round(Math.max.apply(0,v)-Math.min.apply(0,v)):0;if(df>80)o.push({el:g.className,why:'two-column section: columns end '+df+' px apart (max 80)',text:''})});"
    "d.querySelectorAll('details.sub,details.sub>.bd,.st').forEach(function(c){if(!c.getClientRects().length||c.classList.contains('msl'))return;var p=null;"
    "[].forEach.call(c.children,function(x){if(!x.getClientRects().length||getComputedStyle(x).position=='absolute')return;var r=x.getBoundingClientRect();"
    "if(p&&r.top-p.bottom>32&&r.left<p.right&&r.right>p.left)o.push({el:c.className,why:'an empty band of '+Math.round(r.top-p.bottom)+' px inside a card (max 32)',text:(x.textContent||'').slice(0,40)});"
    "p=r})});d.querySelectorAll('details.top').forEach(function(s){var c=s.querySelector(':scope>summary>.cnt'),b=s.querySelector(':scope>.bd');if(!c||!b)return;"
    '(c.textContent.match(/[$]?\\d[\\d.,]*(%|[kMB]\\b|\\s?GB\\b)|[$]\\d[\\d.,]*/g)||[]).forEach(function(v){var t=b.textContent,i=t.indexOf(v),hit=false;for(;i>=0&&!hit;'
    'i=t.indexOf(v,i+1))hit=!/[\\d.]/.test(t.charAt(i-1))&&!/[\\d.]/.test(t.charAt(i+v.length));'
    "if(hit)o.push({el:s.id,why:'headline value '+v+' in the band header and again inside it',text:c.textContent.trim()})})});return o};"
    "d.addEventListener('click',function(x){var c=x.target.closest('code.cp');if(!c)return;x.preventDefault();try{navigator.clipboard.writeText(c.dataset.cp||c.textContent).then(function(){c.classList.add('ok');"
    'setTimeout(function(){c.classList.remove(\'ok\')},1200)})}catch(e){}},true);var oc0=S.getItem(\'kc-oc\');if(oc0&&d.querySelector(\'.ocb[data-oc="\'+oc0+\'"]\')){r.dataset.ocf=oc0;'
    "d.querySelectorAll('.ocb').forEach(function(o){o.setAttribute('aria-pressed',o.dataset.oc==oc0)})}d.addEventListener('click',function(x){var b=x.target.closest('.ocb');if(!b)return;"
    "var k=b.dataset.oc,on=r.dataset.ocf!=k;if(on)r.dataset.ocf=k;else delete r.dataset.ocf;try{if(on)S.setItem('kc-oc',k);else S.removeItem('kc-oc')}catch(e){}"
    "d.querySelectorAll('.ocb').forEach(function(o){o.setAttribute('aria-pressed',on&&o.dataset.oc==k)});if(on){var l=d.querySelector('.ocl[data-ocl='+k+']');if(l)l.scrollIntoView({block:'nearest'})}ms();"
    "ca()});d.addEventListener('scroll',function(x){var e=x.target;if(e.matches&&e.matches(SC))cu(e)},true);function js(k,f){try{return JSON.parse(S.getItem(k))||f}catch(e){return f}}function fca(){S.removeItem('kc-ft');d.querySelectorAll('[data-fsel]').forEach(function(g){delete g.dataset.fsel;"
    "g.querySelectorAll('.fo').forEach(function(r){r.classList.remove('fo')});g.querySelectorAll('.fclr').forEach(function(c){c.hidden=true})});"
    "d.querySelectorAll('[data-ft]').forEach(function(e){e.setAttribute('aria-pressed',false)});ms();ca()}"
    "function fsel(src){var fv=src.dataset.fv,gs=d.querySelectorAll(src.dataset.ft),on=src.getAttribute('aria-pressed')!='true';fca();if(!on)return;"
    ""
    "gs.forEach(function(g){g.dataset.fsel=fv;"
    "g.querySelectorAll('[data-fk]').forEach(function(r){r.classList.toggle('fo',(' '+r.dataset.fk+' ').indexOf(' '+fv+' ')<0)});g.querySelectorAll('.fclr').forEach(function(c){c.hidden=false;"
    "c.querySelector('b').textContent=src.dataset.fl||fv});for(var p=g.closest('details');p;p=p.parentElement&&p.parentElement.closest('details'))p.open=true});src.setAttribute('aria-pressed',true);S.setItem('kc-ft',JSON.stringify([src.dataset.ft,fv]));ms();"
    "ca()}d.addEventListener('click',function(x){if(x.target.closest('.fclr button')){fca();return}var b=x.target.closest('.lgt');if(b){var k=b.dataset.s,h=b.closest('.lgw').classList.toggle('h'+k);"
    "b.setAttribute('aria-pressed',!h);return}var s=x.target.closest('[data-ft]');if(s&&!x.target.closest('a'))fsel(s)});d.addEventListener('keydown',function(x){if(x.key=='Escape'){fca();return}"
    "var s=x.target.closest&&x.target.closest('[data-ft]');if(s&&(x.key=='Enter'||x.key==' ')){x.preventDefault();fsel(s)}});"
    "var f0=js('kc-ft',0),fe=f0&&[].filter.call(d.querySelectorAll('[data-ft]'),function(e){return e.dataset.ft==f0[0]&&e.dataset.fv==f0[1]})[0];if(fe)fsel(fe);"
    "(function(){var g=d.querySelector('.tgs'),bx=d.getElementById('tgq');"
    "if(!g)return;var ts=jp('kc-tg',{}),fs=js('kc-fs',{}),so=js('kc-so',{});function sv(){try{L.setItem('kc-tg',JSON.stringify(ts))}catch(e){}}function fon(){for(var k in fs)if(fs[k].length)return true;return false}"
    "function fok(r){for(var k in fs){if(!fs[k].length)continue;var t=' '+(r.dataset.f||'')+' ';if(!fs[k].some(function(v){return t.indexOf(' '+k+':'+v+' ')>=0}))return false}return true}"
    "function ap(){var lq=!!bx.value||fon();g.classList.toggle('ch',!!ts.ch);g.classList.toggle('all',!!ts.all||lq);g.querySelectorAll('.tgb').forEach(function(b){var on=!ts.all&&!lq&&b.id==ts.op;"
    "b.setAttribute('aria-expanded',on);d.getElementById(b.getAttribute('aria-controls')).classList.toggle('on',on)});d.querySelectorAll('[data-tga]').forEach(function(b){var k=b.dataset.tga;"
    "if(k!='none')b.setAttribute('aria-pressed',!!ts[k])});ca()}function sq(){var v=bx.value.toLowerCase();S.setItem('kc-tgq',bx.value);S.setItem('kc-fs',JSON.stringify(fs));g.querySelectorAll('.tgp').forEach(function(p){var n=0;"
    "p.querySelectorAll('tbody tr[data-k]').forEach(function(r){var o=(!!v&&(r.dataset.k+' '+(r.cells[0].dataset.s||'')+' '+r.textContent).toLowerCase().indexOf(v)<0)||!fok(r);r.classList.toggle('sx',o);if(!o)n++});p.classList.toggle('sx',!n)});ap()}"
    "d.addEventListener('click',function(x){var a=x.target.closest('[data-tga]');if(a){var k=a.dataset.tga;if(k=='none'){ts.all=false;ts.op=''}else ts[k]=!ts[k];sv();ap();return}"
    "var cx=x.target.closest('[data-sfx]');if(cx){fs={};d.querySelectorAll('[data-sf]').forEach(function(b){b.setAttribute('aria-pressed',false)});cx.hidden=true;sq();return}"
    "var sf=x.target.closest('[data-sf]');if(sf){var q=sf.dataset.sf,i=q.indexOf(':'),fk=q.slice(0,i),fv=q.slice(i+1),l=fs[fk]=fs[fk]||[],j=l.indexOf(fv);if(j<0)l.push(fv);else l.splice(j,1);"
    "sf.setAttribute('aria-pressed',j<0);var cb=d.querySelector('[data-sfx]');if(cb)cb.hidden=!fon();sq();return}if(!g.contains(x.target))return;var b=x.target.closest('.tgb');"
    "if(b){ts.op=ts.op==b.id?'':b.id;sv();ap();return}var c=x.target.closest('.tpx');if(c){var t=c.closest('.tgp').dataset.t;ts.op='';ts.all=false;sv();ap();var tb=d.getElementById(t);if(tb)tb.focus();"
    "return}var h=x.target.closest('.tks');if(h){var th=h.parentNode,tr=th.parentNode,ci=[].indexOf.call(tr.children,th),dn=th.getAttribute('aria-sort')=='ascending';srt(th.closest('table'),ci,dn);so[tid(th.closest('table'))]=[ci,dn];S.setItem('kc-so',JSON.stringify(so))}});"
    "function tid(t){var p=t.closest('.tgp');return p.dataset.t+'|'+[].indexOf.call(p.querySelectorAll('table'),t)}"
    "function srt(t,ci,dn){var tb=t.tBodies[0],tr=t.tHead.rows[0],th=tr.cells[ci];if(!th)return;"
    "tr.querySelectorAll('th').forEach(function(z){z.setAttribute('aria-sort','none')});th.setAttribute('aria-sort',dn?'descending':'ascending');[].slice.call(tb.rows).map(function(r){var cl=r.cells[ci];"
    'return[cl.dataset.s!=null?cl.dataset.s:cl.classList.contains("tk")&&r.dataset.k||cl.textContent.trim(),r]}'
    ').sort(function(p,q){var u=parseFloat(p[0]),w=parseFloat(q[0]),nu=String(u)==p[0],nv=String(w)==q[0],o=nu&&nv?u-w:nu?-1:nv?1:p[0].localeCompare(q[0]);return dn?-o:o}'
    ").forEach(function(z){tb.appendChild(z[1])})}d.addEventListener('keydown',function(x){if(x.key=='Escape'&&ts.op&&!ts.all&&!bx.value){var b=d.getElementById(ts.op);ts.op='';sv();ap();if(b)b.focus()}"
    "});g.querySelectorAll('.tgp table').forEach(function(t){var v=so[tid(t)];if(v&&t.tHead)srt(t,v[0],v[1])});"
    "d.querySelectorAll('[data-sf]').forEach(function(b){var q=b.dataset.sf,i=q.indexOf(':');b.setAttribute('aria-pressed',(fs[q.slice(0,i)]||[]).indexOf(q.slice(i+1))>=0)});"
    "var c0=d.querySelector('[data-sfx]');if(c0)c0.hidden=!fon();bx.value=S.getItem('kc-tgq')||'';bx.oninput=sq;sq()})();"
    # a header-only data-tsv: the rows come from the section's tables (the page carries each value once)
    "function tsv(b){var H=b.dataset.tsv.split('\\t'),o=[H.join('\\t')];b.closest('details').querySelectorAll('table.tkt').forEach(function(t){"
    "var h=[].map.call(t.tHead.rows[0].cells,function(c){return c.textContent.toLowerCase()});[].forEach.call(t.tBodies[0].rows,function(r){if(!r.dataset.k)return;var k=r.cells[0],w=k.title.split(' · ');"
    "o.push(H.map(function(l,i){var j=h.indexOf(l),c;if(i==0)return k.dataset.s||r.dataset.k;if(l=='why')return w.slice(1).join(' · ');if(j<0)return '';"
    "c=r.cells[j].cloneNode(true);c.querySelectorAll('.sst').forEach(function(z){z.remove()});return c.textContent.trim().replace(/\\s+/g,' ')}).join('\\t'))})});"
    "return o.join('\\n')}d.querySelectorAll('[data-tsv]').forEach(function(b){b.onclick=function(x){x.preventDefault();x.stopPropagation();"
    "navigator.clipboard.writeText(b.dataset.tsv.indexOf('\\n')<0?tsv(b):b.dataset.tsv).then(function(){b.textContent='copied'})}});var sp=JSON.parse(S.getItem('kc-sp')||'{}'),y=window.KC_Y=S.getItem('kc-y');S.removeItem('kc-sp');S.removeItem('kc-y');"
    "d.querySelectorAll('details.sec').forEach(function(s){s.querySelectorAll(SC).forEach(function(e,i){var v=sp[s.id+i];if(v){e.scrollTop=v[0];e.scrollLeft=v[1]}})});ca();if(y)scrollTo(0,+y)})()"
)
