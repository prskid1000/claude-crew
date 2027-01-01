"""Usage page: the Usage Trends tiles, day rows, spend heatmap and run pages, and the split cells (tokens, cost and time by type in one
stacked form) (moved from usage.py; usage re-exports the names). Dashboard helper methods (`e`, `n1`, `table`, `bar`, `fold`, `when`,
`task_a`, `mr_a`, `row_c`) are supplied in `h`.
Usage: from bossy.lib import usage_page; usage_page.format_usage_html(u, h) · legend(keys, info). Exit codes: none (library).
Sections: L18-317 page · L320-478 split
"""
import datetime, html, re

from _kit import jsonio, paths
from bossy.lib import util
from bossy.lib.util import parse_at, read_json_files
from bossy.lib.usage import _add, _day, _f, _i, _l, _num, board_runs, compact_num
from bossy.lib.usage_context import (
    CTX_CATS, NC, context_gradient, context_legend, context_role_cells, context_steps, context_tip, priced, waste_items, waste_legend, waste_role_cells,
)


# ---- page: render Usage Trends tiles, day rows, spend heatmap, and run pages using page helper methods `h`
def reading_note(u):
    """The panel's note while transcripts are still being read: how far, and the days whose numbers are too low until then ('' when whole)."""
    b = (u or {}).get('unread') or {}
    days = sorted({str(h)[:10] for h in b.get('hours') or []})
    if not days:
        return ''
    gb = lambda k: f"{_f(b.get(k)) / 1e9:.1f}"
    names = ', '.join(datetime.datetime.strptime(d, '%Y-%m-%d').strftime('%a %d %b') for d in days)
    return (f"<div class=u-note><span class='chip warn'>Still reading</span><span>{gb('read')} of {gb('size')} GB of transcripts read: "
            f"<b>tokens, cost, time and context are too low</b> until all is read ({names})</span></div>")


def format_usage_html(u, h, runs_only=False):
    """Build the rendered usage HTML fragments (`{runsN, nRunning, tpm, boardRuns, dayRuns, days, mrs, tiles, ocList, dayRows, spend, pages, usageN}`)."""
    if not u or not (u.get('days') or []):
        return {'runsN': None, 'tiles': '', 'dayRows': [], 'spend': '<p class=empty>No usage yet: bossy.py budget -Usage runs each sweep.</p>', 'pages': {}}
    e, n1, table, bar = h['e'], h['n1'], h['table'], h.get('bar')
    fold, when, task_a, mr_a, row_c = h.get('fold'), h.get('when'), h.get('task_a'), h.get('mr_a'), h.get('row_c')

    tk, usd, mn = (lambda v, k=k: split_num(v, k) for k in ('tokens', 'cost', 'time'))   # one number format: the split cells'

    dy = [dict(d, cx=d['cx'] if d.get('cx') and len(_l(d['cx'].get('car'))) == NC else None) for d in u['days'] if d]   # an older result file has fewer categories
    td, prev = dy[-1], dy[:-1]

    def avg(k):
        vs = [_f(d.get(k)) for d in prev if d.get(k) is not None]
        return sum(vs) / len(vs) if vs else None

    def ssum(k):
        vs = [_f(d.get(k)) for d in dy if d.get(k) is not None]
        return sum(vs) if vs else None

    runs = [r for r in u.get('runs') or [] if r]
    wf_tok, loop = sum(_f(r.get('tok')) for r in runs), sum(_f(r.get('loop')) for r in runs)
    merged, items, rt = sum(_i(r.get('merged')) for r in runs), sum(_i(r.get('items')) for r in runs), u.get('rates') or {}
    hm = u.get('merged') or {}
    on_host, unp = hm.get('source') == 'host', [x for x in u.get('unpriced') or [] if x]

    def pc(a, b):
        return round(100 * _f(a) / _f(b)) if _f(b) else None

    oc = [x for x in (['pass', _f(rt.get('n')) - _f(rt.get('empty')) - _f(rt.get('fail')) - _f(rt.get('stopped')), 'sage', 'pass'], ['empty', rt.get('empty'), 'watch', 'empty'],
                      ['failed', rt.get('fail'), 'act', 'fail'], ['stopped', rt.get('stopped'), 'slate', 'stopped'], ['running', rt.get('running'), 'mt', 'running'],
                      ['stuck', rt.get('stuck'), 'plum', 'stuck'], ['waited', rt.get('wait'), 'mt', 'wait']) if _f(x[1]) > 0]
    share_p = pc(loop, wf_tok) if wf_tok else None
    share_w = bool(wf_tok) and loop / wf_tok > 0.5
    tiles = (f"<div class='tl{' watch' if share_w else ''}' data-mk=review-share title='review + fix share: what review and fix steps take of the workflow tokens (warn over 50%)'>"
             f"<b>{f'{n1(share_p)}<small>%</small>' if share_p is not None else '—'}</b><span>review + fix share</span></div>")
    for o in oc:
        tin = f"<b>{int(_f(o[1]))}</b><span><i style='background:var(--{o[2]})'></i>{o[0]} steps</span>"
        tiles += (f"<div class=tl title='{o[0]} steps in 7 days'>{tin}</div>" if o[3] == 'pass' else
                  f"<button type=button class='tl ocb' data-oc={o[3]} aria-pressed=false title='{o[0]} steps: open the list'>{tin}</button>")

    def per_mr(base, n):
        if not n:
            return None
        return {'tok': _f(base['tok']) / n, 'in': _f(base['in']) / n, 'out': _f(base['out']) / n, 'cr': _f(base['cr']) / n, 'cw': _f(base['cw']) / n,
                'cs': [_f(x) / n for x in base['cs']] if base.get('cs') is not None else None, 'unp': _f(base.get('unp')) / n, 'unpM': base.get('unpM')}

    def s7(xs):
        c = None
        for x in xs:
            if x.get('cs') is not None:
                c = _add(c, x['cs'], 4)
        return {k: sum(_f(x.get(k)) for x in xs) for k in ('tok', 'in', 'out', 'cr', 'cw', 'unp')} | {'cs': c, 'unpM': ', '.join(x['model'] for x in unp)}

    def tpm_t(lbl, o, tip):
        t = f'{lbl}: {tip}' + (f"\n{split_tip(o, 'per MR:')}" if o else '')
        return f"<div class=tl data-mk=tokens-per-mr title='{e(t)}'><b>{f'{tk(o['out'])}<small>out</small>' if o else '—'}</b><span>{e(lbl)}</span></div>"

    if on_host:
        hn = _i(hm.get('n'))
        tpm = tpm_t('tokens per merged MR', per_mr(s7(dy), hn), f"over {hn} MR(s) merged on the git host in 7 days ({merged} by workflows, {items} item(s)), all work included")
    else:
        tpm = tpm_t('tokens per workflow MR', per_mr(s7(runs), merged), f'over {merged} MR(s) merged by workflows in 7 days ({items} item(s), no git-host login)')
    roles = sorted((r for r in u.get('byRole') or [] if r), key=lambda r: -_f(r.get('sum')))
    r_all = sum(_f(r.get('sum')) for r in roles)
    top = roles[0] if roles else None
    spend = None
    from bossy.lib import supervise_stats
    if not runs_only:
        heat = supervise_stats.format_metric_heat
        mdl = sorted((m for m in u.get('byModel') or [] if m), key=lambda m: -_f(m.get('sum')))[:5]   # two generations of two models beside a third are in use at once
        w_by = waste_role_cells(waste_items(context_steps(u)))
        sp_rows = []
        for r0 in roles:
            mt = sum(_f(m.get('sum')) for m in r0.get('models') or [] if m)
            msh = [round(100 * sum(_f(m.get('sum')) for m in r0.get('models') or [] if str(m.get('k')) == str(md['k'])) / mt) if mt else 0 for md in mdl]
            tok0 = {k: r0.get(k) for k in ('cost', 'in', 'out', 'cr', 'cw', 'cs', 'unp', 'unpM')} | {'tok': r0.get('sum')}
            tim0 = {'min': None if _i(r0.get('tmN')) else r0.get('avgMin'), 'tm': [_f(x) / _i(r0['tmN']) for x in r0.get('tm') or []] if _i(r0.get('tmN')) else None, 'tmN': 1}
            cxc = context_role_cells(r0, tk)
            wsc = w_by.get(str(r0['k'])) or {'v': [0, 0, 0], 'tx': ['', '', ''], 'tips': ['none', 'none', 'none'], 'ignored': ''}
            w_tone = ['warn' if wsc['v'][0] else '', 'act' if wsc['v'][1] else '', '']
            types = ' · '.join(f"{t['k']} {t['n']} steps, avg {tk(t['avg'])}" for t in r0.get('types') or [] if t)
            title = f"{r0['k']}: {types}" + (f"\n{context_tip(r0['cx'])}" if r0.get('cx') and _i(r0['cx'].get('n')) else '') + ('\nwaste ignored: ' + ' · '.join(x.replace(' · ', ', ') for x in wsc['ignored'].split('\n')) if wsc.get('ignored') else '')
            t3 = (f"{mn(r0.get('avgMin'))}, avg of {r0['n']} steps: active time" + (f", wall clock for the {r0['wallN']} without a split" if _i(r0.get('wallN')) else '')
                  + (f"; the cell: the {r0['tmN']} with one\n{split_tip({'tm': tim0['tm']})}" if _i(r0.get('tmN')) else ''))
            t4 = f"{mn(r0.get('p90Min'))}, p90 of {r0['n']} steps (active time" + (f"; wall clock for {r0['wallN']}" if _i(r0.get('wallN')) else '') + ')'
            sp_rows.append({'n': str(r0['k']), 'sub': f"{cxc['ag']} agent{'s' if cxc['ag'] != 1 else ''}" if cxc['ag'] else None, 'title': title,
                            'v': [_f(r0['n']), _f(r0['sum']), 100 * _f(r0['sum']) / r_all if r_all else 0, _f(r0.get('avgMin')), _f(r0.get('p90Min'))] + [float(x) for x in msh] + cxc['v'] + wsc['v'],
                            'sk': ['', 'tc', '', 'time', ''], 'so': [None, tok0, None, tim0, None], 'tone': [None] * (8 + len(mdl) + NC) + w_tone,
                            'tips': ['', '', '', t3, t4] + ['' for _ in mdl] + cxc['tips'] + wsc['tips'],
                            'tx': [str(r0['n']), tk(r0['sum']), f"{_num(pc(r0['sum'], r_all))}%", mn(r0.get('avgMin')), mn(r0.get('p90Min'))] + [f'{x}%' if x else '' for x in msh] + cxc['tx'] + wsc['tx']})
        cols = ['steps', 'tokens · est. cost', 'share', 'avg time', 'P90 time'] + [re.sub('^claude-', '', str(m['k'])) for m in mdl] + ['avg start', 'avg peak', 'start / peak'] + [c[1] for c in CTX_CATS] + ['fixable', 'open', 'fixed']
        groups = [g for g in (['Spend', 5], ['Model mix', len(mdl)], ['Context', 3 + NC], ['Waste', 3]) if g[1]]
        np_ = f" · no price: {', '.join(f'{x['model']} {tk(x['tok'])}' for x in unp)}" if unp else ''
        info = ('a column shaded by its peak (a split cell: each tile by its type\'s peak, named in the column head) · Spend: time = active (model + tools + waiting), wall clock where no split is recorded · '
                'Model mix: the five most used models, each one\'s share of the role\'s tokens · Context: start = the first model call\'s context (the instruction load), peak = the largest call, the source columns: each source\'s share of the tokens re-sent with every call '
                f'(bossy.py usage -Context -Type <role>) · Waste: {waste_legend()} · hover a role for its step types and context{np_}')
        inner = heat(sp_rows, cols, 'role · metric', 'spend-role', groups) + legend(f"shade = column peak · amber fixable · red open · {context_legend()}{' · some models have no price: ≥ = the priced part' if unp else ''}", info)
        extra = f"<span class=fsm title='sessions and agents of this workspace, last 7 days; other projects on this machine are not counted'>this workspace, 7 days{', also from before the reset' if u.get('cutInside') else ''} · top: {e(top['k'])}, {_num(pc(top['sum'], r_all))}% of the tokens</span>" if top else ''
        spend = fold('u-spend', 'Per role', len(roles), tag='h4', cls='sub st uc ur', extra=extra, inner=inner)

    def step_rows(ss):
        out = []
        for s in ss:
            tip = split_tip(s, str(s.get('label') or ''))
            chip = {'pass': 's-act', 'running': 's-fin', 'stuck': 's-stuck', 'fail': 's-stuck'}.get(s.get('result'), 's-oth')
            out.append([s.get('label'), s.get('role'), re.sub('^claude-', '', str(s.get('model') or '')), {'h': split_cell(s, 'tc', tip)},
                        {'h': split_cell(s, 'time', split_tip({k: s.get(k) for k in ('tm', 'tmN', 'min')}))}, s.get('tools'),
                        {'h': f"<span class='chip {chip}'>{e(s.get('result'))}</span>"}, f"{s.get('round')}{f' · retry {s['retry']}' if s.get('retry') else ''}"])
        return out

    def kind_of(r):
        if r.get('kind'):
            return str(r['kind'])
        if re.fullmatch(r'(kitty \d+( · )?)+', str(r.get('roles') or '')):
            return 'kit'
        return 'test' if 'checky' in str(r.get('roles') or '') else 'build'

    resumed = {str(r['id']) for r in runs if _i(r.get('resumed'))}

    def seg_bar(r):
        tot = max(1, _i(r.get('total')))
        ps = [(k, c, n) for k, c in (('pass', 'sage'), ('empty', 'watch'), ('fail', 'act'), ('running', 'slate'), ('stuck', 'plum'), ('stopped', 'mt'), ('wait', 'mt'))
              if (n := len([s for s in r.get('steps') or [] if s.get('result') == k]))]
        tt = e(' · '.join(f'{k} {n}' for k, _, n in ps))
        segs = ''.join("<i class=" + c + " style='width:" + str(n1(100 * n / tot)) + "%'></i>" for _, c, n in ps)
        return f"<span class='bar sb3' title='{tt}'>{segs}</span><span class=bl>{r.get('done')}/{r.get('total')} steps</span>"

    lb_of = lambda r: r['label'] if str(r.get('label') or '').strip() else r['run']
    page_of = lambda r: f"supervise-runs/{urllib_quote(str(r['id']))}.html"

    def head(r):
        bp = _f(r.get('spent')) / _f(r['cap']) if r.get('cap') else 0
        t = e(f"{r['run']} · {r['id']}" + (f"\n{r['mandate']}" if r.get('mandate') else ''))
        s = (f"<span class=gn0 title='{t}'>{e(lb_of(r))}</span><span class='chip k-{e(kind_of(r))}'>{e(kind_of(r))}</span>" + ("<span class='chip s-oth'>resumed</span>" if str(r['id']) in resumed else '')
             + ("<span class='chip s-act'>running</span>" if r.get('status') == 'running' else '') + seg_bar(r))
        s += split_cell(r, 'tc', split_tip(r)) + split_cell(r, 'time', split_tip({k: r.get(k) for k in ('tm', 'tmN', 'tmAll', 'wall')}))
        if _i(r.get('merged')):
            s += f"<span class='chip s-act'>{r['merged']} merged</span>"
        if r.get('cap') and (r.get('status') == 'running' or bp >= 0.8) and bar:
            s += bar(_f(r.get('spent')), _f(r['cap']), f"budget {tk(r.get('spent'))} of {tk(r['cap'])}", 'watch' if bp >= 0.8 else '')
        return s

    ix = [t for t in read_json_files(paths.kit_path('tasks')) if t.get('envRuns')]

    def res_of(r):
        out = []
        if kind_of(r) == 'test':
            from bossy.lib import outcomes
            q = outcomes.run_qa(r, ix)
            if q:
                tip = e(f"tasks: {len(q.get('closed') or [])} closed · {len(q.get('failed') or [])} failed testing · {len(q.get('untested') or [])} untested")
                cl = 's-stuck' if q.get('fail') else 's-oth' if q.get('nt') else 's-act'
                out.append(f"<span class='chip {cl}' data-tip='{tip}'>checks: {q.get('pass')} pass · {q.get('fail')} fail{f' · {q['nt']} not tested' if q.get('nt') else ''}</span>")
            else:
                out.append("<span class='chip s-oth'>no QA result recorded</span>")
        if _i(r.get('merged')):
            out.append(f"<span class='chip s-act'>{r['merged']} MR(s) merged</span>")
        bad = [s for s in r.get('steps') or [] if s.get('result') in ('fail', 'empty', 'stopped', 'stuck')]
        if bad:
            out.append(f"<span class='chip s-oth' data-tip='{e(chr(10).join(f'{s.get('label')}: {s.get('result')}' for s in bad))}'>{len(bad)} step(s) errored</span>")
        return ''.join(out)

    def links_of(r):
        ts = [t for t in r.get('tasks') or [] if t]
        ms = []
        from _kit.host import mr_link as ml
        for m in list(r.get('mrAll') or []) + [x for s in r.get('steps') or [] for x in s.get('mrs') or []]:
            if not m:
                continue
            try:
                lk = ml(m) or {}
            except Exception:
                lk = {}
            v = lk.get('url') or lk.get('text') or m
            if v not in ms:
                ms.append(v)
        if not ts and not ms:
            return ''
        return f"<span class=lks>{' '.join([task_a(t) for t in ts] + [mr_a(m) for m in ms])}</span>"

    dev_runs = [r for r in runs if kind_of(r) != 'kit']
    day_of = lambda r: _day(r.get('started') or r.get('at'))
    shown = sorted((r for r in dev_runs if r.get('status') != 'running'), key=lambda r: str(r.get('at')), reverse=True)[:25]

    def step_tbl(r):
        def mk():
            t = table(['Step', 'Role', '~Model', 'Tokens · cost', 'Time', '~Tools', 'Result', '~Round'], step_rows(sorted(r.get('steps') or [], key=lambda s: -_f(s.get('tok')))))
            return re.sub(r'<button type=button class=sa[^>]*>[^<]*</button>', '', t.replace("<tr class='f more'>", '<tr class=f>'))
        if not row_c or r.get('status') == 'running':
            return mk()
        from bossy.lib import dash_live
        get_row, add_row = dash_live.dash_row, dash_live.add_dash_row
        sk = f"steps|usage.py:{STEP_TABLE_VERSION}|{jsonio.compact(r.get('steps') or [])}"
        sh = get_row(row_c, sk)
        return add_row(row_c, sk, mk()) if sh is None else sh

    pages = {}
    for r in [r for r in dev_runs if r.get('status') == 'running'] + shown:
        lk = links_of(r)
        pages[str(r['id'])] = (f"<div class='ru'><div class=rh>{head(r)}{res_of(r) if r.get('status') != 'running' else ''}</div></div>"
                               + (f'<p class=rpl>Tasks and MRs: {lk}</p>' if lk else '') + f"<div class='sy rst'>{step_tbl(r)}</div>"
                               + legend(split_legend(), 'tokens · cost: a tile per type (its cost below) and the total · time: model, tools, waiting and their total (active time; the clock time: hover) · hover a cell for every type'))
    oc_why = {'wait': 'waits on', 'stopped': 'stopped at', 'stuck': 'stuck at', 'fail': 'failed at', 'empty': 'empty answer from', 'running': 'running'}
    oc_list = None
    if not runs_only and when:
        parts = []
        try:   # the list opens on its steps by failure type (owner 2026-12-05): the tile's count, grouped; the agents' action per type stays in learny prep
            from bossy.lib import outcomes
            fgs = outcomes.step_failure_groups(runs)
        except Exception:
            fgs = None
        for o in (o for o in oc if o[3] != 'pass'):
            ok = o[3]
            ft = [[g['sig'] + (f" · {g['fixed']}" if g.get('fixed') else ''), str(g['n']), g['kinds'], g['roles'], g['repos'], g['example']] for g in fgs or [] if g['result'] == ok]
            by_type = (table(['Failure type', 'Steps', 'Step kinds', 'Agents', 'Repos', 'Latest'], ft) if ft else
                       '<p class=m>By failure type: unknown (the grouping failed)</p>' if fgs is None and ok in ('fail', 'stopped', 'wait') else '')
            ss = [(r, s) for r in runs for s in r.get('steps') or [] if s and str(s.get('result')) == ok]
            ss = sorted(ss, key=lambda x: -_f(x[1].get('min'))) if ok in ('stopped', 'wait') else sorted(ss, key=lambda x: str(x[1].get('at')), reverse=True)
            oc_r = []
            for r, s in ss:
                sl, tp = str(s.get('label') or ''), str(s.get('type') or '')
                run_c = (f"<a class=rk href='{page_of(r)}' data-dw='{e(f'Run {lb_of(r)}')}'>{e(lb_of(r))}</a>" if str(r['id']) in pages else
                         f"{e(lb_of(r))} <code class=cp title='Click to copy'>bossy.py report -Run {e(r['run'])}</code>")
                oc_r.append([{'h': run_c + (" <span class='chip s-act'>live</span>" if ok == 'running' and r.get('status') == 'running' else '')}, str(s.get('role') or ''),
                             {'h': ' '.join(task_a(t) for t in r.get('tasks') or [] if t)}, sl, {'h': when(s.get('t0') or s.get('at'))}, mn(s.get('min')),
                             f"{oc_why[ok]} {f'{tp} ({sl.split(':', 1)[1]})' if ':' in sl else tp}"])
            parts.append(f"<div class=ocl data-ocl={ok}>{by_type}{table(['Run', 'Agent', 'Task', 'Step', 'Since', 'How long', 'Why'], oc_r)}</div>")
        oc_list = ''.join(parts)
    b_all = board_runs(parse_at(u.get('since')) or (util.now() - datetime.timedelta(days=7)), u)   # param-ok: get_usage's days default
    b_runs = b_all   # kit runs count too: the header, Runs started and the Runs map's kind chips are one count
    by_day = {}
    for r in runs + b_runs:
        dk = day_of(r)
        if dk:
            by_day.setdefault(dk, []).append(r)
    c_avg, t_avg, ud = avg('cost'), avg('tok'), [str(d['day']) for d in dy]
    np2 = f" · no price for {', '.join(f'{tk(x['tok'])} tokens of {x['model']}' for x in unp)}: a cost with ≥ leaves them out" if unp else ''
    usd0 = lambda v: '<$1' if 0 < _f(v) < 0.5 else f'${round(_f(v)):,}'
    low = {str(h)[:10] for h in (u.get('unread') or {}).get('hours') or []}   # days with transcripts still being read: a lower bound
    least = lambda tx, on: f"≥{tx.lstrip('≥')}" if on and tx and tx != 'no price' else tx
    day_cost = lambda d: priced(_f(d.get('cost')), _f(d.get('unp')), _f(d.get('tok')), usd0(d.get('cost'))) if d.get('tok') else ''
    c_tx, c_7 = [least(day_cost(d), d['day'] in low) for d in dy], least(priced(_f(ssum('cost')), sum(_f(d.get('unp')) for d in dy), _f(ssum('tok')), usd0(ssum('cost'))), low)
    u_rows = [{'n': 'Est. cost', 'mk': 'cost-day', 'title': f"est. cost per day (budget.prices); 7 d: sum{f' · avg of the 6 days before today {usd(c_avg)}' if c_avg is not None else ''}{np2}",
               'v': [None if d.get('cost') is None and not d.get('unp') else _f(d['cost']) for d in dy], 'fmt': usd0, 'tx': c_tx, 't': c_7, 'cls': 'ws', 'keep': True, 'sk': 'cost', 'so': dy,
               'tips': [f'\n{split_tip(d)}' for d in dy]},
              {'n': 'tokens, all kinds', 'mk': 'tokens-day', 'title': f"tokens per day, all agents: output + fresh in + cache write + cache read (most are cache reads); 7 d: sum{f' · avg of the 6 days before today {tk(t_avg)}' if t_avg is not None else ''}",
               'v': [None if d.get('tok') is None else _f(d['tok']) for d in dy], 'fmt': tk, 'tx': [least(tk(d['tok']), d['day'] in low) if d.get('tok') else '' for d in dy], 't': least(tk(ssum('tok')), low), 'keep': True, 'sk': 'tokens', 'so': dy, 'tips': [f'\n{split_tip(d)}' for d in dy]}]

    def cx_t(d):
        if not d.get('cx'):
            return 'no context record'
        car, add = d['cx']['car'], d['cx']['add']
        ct = max(1.0, sum(car))
        return f"\ncarried {tk(ct)} · added {tk(sum(add))}\n" + '\n'.join(f'{n} {tk(max(0, x))} ({max(0, round(100 * x / ct))}%)' for (_, n), x in zip(CTX_CATS, car))

    def cx_r(d):
        rp = (d.get('cx') or {}).get('role')
        if not rp:
            return ''
        return '\n' + ' · '.join(f'{k} {tk(v)}' for k, v in sorted(((str(k), _f(v)) for k, v in rp.items()), key=lambda kv: -kv[1]))

    cx_days = [d for d in dy if d['cx']]
    u_rows += [{'n': 'Context mix', 'mk': 'context-mix-day', 'gl': True, 'title': 'tokens re-sent in context per day (each call carries what is in context), the bar: its sources (hover a day; bossy.py usage -Context)',
                'v': [sum(_f(x) for x in d['cx']['car']) if d.get('cx') else None for d in dy], 'fmt': tk, 't': tk(sum(_f(x) for d in cx_days for x in d['cx']['car'])),
                'sb': [context_gradient(d['cx']['car']) if d.get('cx') else '' for d in dy], 'tips': [cx_t(d) for d in dy]},
               {'n': 'Peak context', 'mk': 'context-peak-day', 'title': 'the largest context of one model call that day; 7 d: the highest', 'v': [_f(d['cx']['pk']) if d.get('cx') else None for d in dy],
                'fmt': tk, 't': tk(max([_f(d['cx']['pk']) for d in cx_days] + [0.0])), 'tips': [f"{tk(d['cx']['pk'])}{cx_r(d)}" if d.get('cx') else 'no context record' for d in dy]}]
    for dr in u_rows:
        dr['d'] = ud
    outs = [sum(_f(p['v']) for p in sp['p4'] if p['k'] == 'out') if sp['ok'] else None for sp in (split_parts(d, 'tokens') for d in dy)]
    u_out = sum(_f(v) for v in outs)
    u_ex = ' · '.join(x for x in (f'output tokens {least(tk(u_out), low)} in 7 d, all kinds {least(tk(ssum('tok')), low)}' if u_out else '', f"top: {top['k']} {_num(pc(top['sum'], r_all))}%" if top and r_all else '') if x)
    u_rows = [{'hd': 'Usage', 'g': 'usage', 'ex': e(u_ex), 'pick': [{'l': 'output tokens', 'd': ud, 'v': outs, 'fmt': tk, 'tx': [least(tk(v), d['day'] in low) if v else '' for v, d in zip(outs, dy)], 't': least(tk(u_out), low)},
                                                                    {'l': 'cost of all tokens', 'd': ud, 'v': u_rows[0]['v'], 'fmt': usd0, 'tx': c_tx, 't': c_7}]}] + u_rows
    n_running = len([r for r in runs if r.get('status') == 'running']) + len([r for r in b_runs if r.get('live')])
    n_ended = len(runs) + len(b_runs) - n_running
    return {'runsN': f'{n_ended} ended in 7 days' if n_ended else 0, 'nRunning': n_running, 'tpm': tpm, 'boardRuns': b_all, 'dayRuns': by_day, 'days': dy,
            'mrs': [m for m in u.get('mrList') or [] if m], 'tiles': tiles, 'ocList': oc_list, 'dayRows': u_rows, 'spend': spend, 'pages': pages, 'usageN': f"{tk(td.get('tok'))} tokens today"}


STEP_TABLE_VERSION = 1   # bump when step_rows / split cells change: the dash row cache keys on it (ps1 keyed on the code text)


def urllib_quote(s):
    import urllib.parse
    return urllib.parse.quote(s, safe='')


# ---- split: tokens, cost and time by type in one stacked form
def split_parts(o, kind):
    """Return 2-bucket and 4-bucket tool-time or token splits `{ok, p4, p2}`."""
    o = o or {}
    p = lambda k, lbl, v: {'k': k, 'l': lbl, 'v': _f(v) if v is not None else None, 'c': None}
    none = {'ok': False, 'p4': [], 'p2': []}
    if kind == 'tc':
        t0, c0 = split_parts(o, 'tokens'), split_parts(o, 'cost')
        if c0['ok'] and t0['ok']:
            for i in range(4):
                t0['p4'][i]['c'] = c0['p4'][i]['v']
            for i in range(2):
                t0['p2'][i]['c'] = c0['p2'][i]['v']
        return t0
    if kind == 'time':
        t = _l(o.get('tm'))
        if o.get('tm') is None or len(t) < 6:
            return none
        tl = _f(t[1]) + _f(t[2]) + _f(t[3]) + _f(t[4])
        return {'ok': True, 'p4': [p('mo', 'model', t[0]), p('to', 'tools', tl), p('wa', 'waiting', t[5])], 'p2': [p('mo', 'model', t[0]), p('tw', 'tools + waiting', tl + _f(t[5]))]}
    if kind == 'cost':
        c = _l(o.get('cs'))
        if o.get('cs') is None or len(c) < 4:
            return none
        v = [c[1], c[0], c[3], c[2]]
    elif o.get('out') is None and o.get('cr') is None:
        return none
    else:
        v = [o.get('out'), o.get('in'), o.get('cw'), o.get('cr')]
    return {'ok': True, 'p4': [p('out', 'output', v[0]), p('in', 'fresh in', v[1]), p('cw', 'cache write', v[2]), p('cr', 'cache read', v[3])],
            'p2': [p('wk', 'work (output + fresh in)', _f(v[0]) + _f(v[1])), p('ca', 'cache (write + read)', _f(v[2]) + _f(v[3]))]}


def split_num(v, kind):
    """Format a compact split cell numeric value."""
    if v is None:
        return '—'
    d = _f(v)
    if kind == 'cost':
        return '<$0.01' if 0 < d < 0.005 else '$' + (f'{d:,.0f}' if d >= 1000 else f'{d:.2f}')
    if kind == 'time':
        return f"{f'{round(d / 60, 1):.1f}'.rstrip('0').rstrip('.')} h" if d >= 90 else f'{round(d)} min'
    return '0' if d <= 0 else compact_num(d)


def cost_text(v, o):
    """A cost of the record o: 'no price' or a lower bound when a model of it has none in budget.prices."""
    return priced(_f(v), _f((o or {}).get('unp')), _f((o or {}).get('tok')) or sum(_f((o or {}).get(k)) for k in ('in', 'out', 'cr', 'cw')), split_num(_f(v), 'cost'))


def split_tip(o, head=''):
    """Format a tooltip showing tokens, cost per type/totals, and time splits."""
    o = o or {}
    tk, cs = split_parts(o, 'tokens'), split_parts(o, 'cost')
    cn = lambda i: f" · {cost_text(cs['p4'][i]['v'], o) if _f(tk['p4'][i]['v']) else split_num(0, 'cost')}" if cs['ok'] else ''
    ls = [head] if head else []
    if o.get('tok') is not None or o.get('out') is not None:
        if tk['ok']:
            for i in range(4):
                ls.append(f"{tk['p4'][i]['l']} {split_num(tk['p4'][i]['v'], 'tokens')}{cn(i)}")
        else:
            ls.append('token split not recorded')
        tot = sum(_f(x['v']) for x in tk['p4']) if tk['ok'] else o.get('tok')
        tail = f" · {cost_text(sum(_f(x['v']) for x in cs['p4']), o)}" if cs['ok'] else f" · {cost_text(o['cost'], o)}" if o.get('cost') is not None else ' · no price' if _f(o.get('unp')) else ' · not priced'   # a command's estimate: no model call
        ls.append(f"total {split_num(tot, 'tokens')} tokens{tail}")
    if _f(o.get('unp')) > 0:
        ls.append(f"no price for {split_num(o['unp'], 'tokens')} of the tokens ({o.get('unpM') or 'model not recorded'}: add it to budget.prices)")
    tm, t = split_parts(o, 'time'), _l(o.get('tm'))
    el = o['wall'] if o.get('wall') is not None else o.get('min')
    if tm['ok']:
        ls.append(f"model {split_num(t[0], 'time')} · tools {split_num(tm['p4'][1]['v'], 'time')} (builds + tests {split_num(t[1], 'time')}, CI {split_num(t[2], 'time')}, browser / QA {split_num(t[3], 'time')}, "
                  f"other {split_num(t[4], 'time')}) · waiting {split_num(t[5], 'time')} (gate queue, leases, questions, monitors)")
        ls.append(f"total {split_num(sum(_f(x) for x in t[:6]), 'time')} active" + (f", added over {o['tmN']} agents or steps (parallel ones count each)" if _i(o.get('tmN')) > 1 else '')
                  + (f" · first to last line {split_num(el, 'time')}, idle between turns included" if el is not None else ''))
    elif el is not None:
        part = f": {_i(o.get('tmN'))} of {o.get('tmAll')} steps have one (a transcript read before the split was recorded stays without; new steps get it)" if _i(o.get('tmAll')) > 0 and _i(o.get('tmN')) < _i(o.get('tmAll')) else ''
        ls.append(f"elapsed {split_num(el, 'time')} · time split not recorded{part}")
    return '\n'.join(ls)


def split_total(o, kind, sp):
    """The total tile: always the sum of its parts (elapsed clock time: the tooltip)."""
    s = sum(_f(x['v']) for x in sp['p4'])
    cs = [x['c'] for x in sp['p4'] if x.get('c') is not None]
    return {'k': 'tot', 'l': 'total', 'v': s, 'c': sum(_f(x) for x in cs) if cs else None}


def _heat_shade(r):
    from bossy.lib import supervise_stats
    return supervise_stats.heat_shade(r)


def split_cell(o, kind, tip, peaks=None, heat=False, now=False):
    """Render a responsive token/time split cell (p4 wide, p2 medium, total narrow)."""
    o = o or {}
    enc = lambda s: html.escape(str(s))
    sp = split_parts(o, kind)
    nk = 'tokens' if kind == 'tc' else kind
    if not sp['ok']:
        tot = o.get('cost') if kind == 'cost' else (o['wall'] if o.get('wall') is not None else o.get('min')) if kind == 'time' else o.get('tok')
        tx = '—' if tot is None else f"{cost_text(tot, o) if kind == 'cost' else split_num(tot, nk)}{f' {cost_text(o['cost'], o)}' if kind == 'tc' and o.get('cost') is not None else ''}"
        if tot is not None:
            why = ('not split' if kind == 'cost' else f"split: {_i(o.get('tmN'))} of {o.get('tmAll')} steps" if kind == 'time' and 0 < _i(o.get('tmN')) < _i(o.get('tmAll')) else
                   'wall clock' if kind == 'time' else 'split not recorded')
            nr = f'<small class=knr>{why}</small>'
        else:
            nr = ''
        if heat:
            return f"<i class='kst k0{' nw' if now else ''}' title='{enc(tip)}'><b>{enc(tx)}</b>{nr}</i>"
        return f"<span class='gc ks kd-{kind} k0' title='{enc(tip)}'><b>{enc(tx)}</b>{nr}</span>"
    tt = split_total(o, kind, sp)

    def tile(pt, cl):
        sh = ''
        if heat:
            v = _heat_shade(_f(pt['v']) / _f(peaks[pt['k']])) if peaks and _f(peaks.get(pt['k'])) > 0 and _f(pt['v']) > 0 else 0
            sh = f" style='--a:{_num(v)}%'"
        vx = '—' if pt['v'] is None else '0' if _f(pt['v']) <= 0 else split_num(pt['v'], nk)   # never recorded: a dash, never 0
        cost = f"<small>{enc(cost_text(pt['c'], o) if _f(pt['v']) else split_num(0, 'cost'))}</small>" if pt.get('c') is not None else '<small>no price</small>' if kind == 'tc' and _f(o.get('unp')) and _f(pt['v']) > 0 else ''
        return f"<b class='kq k-{pt['k']} {cl}'{sh}>{enc(vx)}{cost}</b>"

    vs = sum(_f(x['v']) for x in sp['p4'])
    bar = '<span class=kb aria-hidden=true>' + ''.join(f"<i class='k-{x['k']}' style='flex-grow:{round(1000 * _f(x['v']) / max(1e-9, vs))}'></i>" for x in sp['p4'] if _f(x['v']) > 0) + '</span>'
    body = f"<span class=kr4>{''.join(tile(x, 'k4') for x in sp['p4'])}{''.join(tile(x, 'k2') for x in sp['p2'])}{tile(tt, 'kt')}</span>{bar}"
    if heat:
        return f"<i class='kst kd-{kind}{' nw' if now else ''}' title='{enc(tip)}'>{body}</i>"
    return f"<span class='gc ks kd-{kind}' title='{enc(tip)}'>{body}</span>"


def split_peaks(objs, kind):
    """Find peak values per split key and overall total across records."""
    pk = {}
    for o in (o for o in objs if o):
        sp = split_parts(o, kind)
        if not sp['ok']:
            continue
        for pt in sp['p4'] + sp['p2'] + [split_total(o, kind, sp)]:
            if _f(pt['v']) > _f(pk.get(pt['k'])):
                pk[pt['k']] = _f(pt['v'])
    return pk


def split_legend():
    sw = lambda k, lbl: f"<i class='lgk k-{k}'></i>{lbl}"
    return (f"<span class=kleg>Tokens: {sw('out', 'output')} {sw('in', 'fresh')} {sw('cw', 'cache write')} {sw('cr', 'cache read')} {sw('tot', 'total')} · "
            f"Time: {sw('mo', 'model')} {sw('to', 'tools')} {sw('wa', 'waiting')}</span>")


def split_head(kind):
    nm = ([('mo', 'Model', 'k4'), ('to', 'Tools', 'k4'), ('wa', 'Wait', 'k4'), ('mo', 'Model', 'k2'), ('tw', 'Tools+wait', 'k2')] if kind == 'time' else
          [('out', 'Out', 'k4'), ('in', 'Fresh', 'k4'), ('cw', 'C-write', 'k4'), ('cr', 'C-read', 'k4'), ('wk', 'Work', 'k2'), ('ca', 'Cache', 'k2')])
    return f"<span class='kst kh kd-{kind}'><span class=kr4>{''.join(f'<b class={chr(39)}kq k-{a} {c}{chr(39)}>{b}</b>' for a, b, c in nm)}<b class='kq k-tot kt'>Total</b></span></span>"


def legend(keys, info=''):
    """Format a compact swatch legend with optional tooltip explanation."""
    from bossy.lib.supervise_stats import enc as _enc   # WebUtility.HtmlEncode: ' -> &#39;, not html.escape's &#x27;
    enc = _enc(info)
    return f"<div class=hk>{keys}{f' <span class=hki tabindex=0 role=note title={chr(39)}{enc}{chr(39)} aria-label={chr(39)}{enc}{chr(39)}>&#9432;</span>' if info else ''}</div>"
