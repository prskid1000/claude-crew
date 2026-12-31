"""settings_edit (core): the dashboard Settings section's edit in place (lib/settings_edit.py; owner 2026-12-01, local server 2026-12-02):
edit_js (the page JS in settings-edit.js: a control per type under the row; a Save is a signed POST to kitbag_serve.py) and the section's rows.
Usage: from bossy.lib import settings_edit (the dashboard renderer). Exit codes: none (functions only).
Sections: L11-15 page js · L18-115 rows"""
import html, json, os.path as osp, re

from _kit import config, jsonio, paths
from bossy.lib import util


# ---- page js: the edit controls, signing and saving (tests run kcSetCore in node)
def edit_js():
    """Emit dashboard JS (`kcSetCore`) that signs setting edits and POSTs them to the local server."""
    with open(osp.join(osp.dirname(__file__), 'settings-edit.js'), encoding='utf-8') as fh:
        return re.sub(r'\A(//[^\n]*\n)+', '', fh.read()).rstrip('\n')   # the section marker is not page JS (ps1 parity)


# ---- rows: the Settings section's data
FACETS = {'ly': 'level', 'a': 'audience', 'kd': 'kind', 'c': 'class', 's': 'state'}
ORDER = {'ly': ['default', 'org', 'user', 'machine'], 'c': ['a', 'b', 'c']}
NAMES = {'c:a': ('free', 'class a: may be turned off freely'), 'c:b': ('needs a word', 'class b: off only with its replacement, on an owner word (a decision id)'),
         'c:c': ('fixed', 'class c: fixed, read-only here'), 's:changed': ('set by a person', 'a person set it, at any time'),
         's:week': ('changed in 7 days', 'keys with a value changed in 7 days; the tile badges count the values')}


def facets(p):
    """A row's facet tokens (data-f)."""
    if not p:
        return ''
    return ' '.join([f"a:{p.get('a') or ''}", f"kd:{p.get('kd') or ''}", f"c:{p.get('c') or ''}"] + [f'ly:{x}' for x in p.get('lys') or [] if x] + [f's:{x}' for x in p.get('s') or [] if x])


def layer(p):
    return str(p.get('ly')) if p and str(p.get('ly')) in ('user', 'machine', 'org') else None


def edit_parts(setx, e=html.escape, prm=()):
    """Assemble settings-edit UI rows, facet chips, edit note + JSON payload, and page token."""
    rows = {}
    for r in (setx or {}).get('rows') or []:
        if r:
            rows[str(r.get('k'))] = r
    prm_k = {str(p.get('key')): 1 for p in prm or [] if str(p.get('ctx') or '') in ('', '_') and not int((rows.get(str(p.get('key'))) or {}).get('n') or 0) > 0}
    # the page token (new each sweep) apart from the rows: the rows' section file stays unchanged, unwritten (rule-minimal-disk)
    sx_k = json.dumps({'build': str(setx.get('build') or ''), 'exp': setx.get('exp'), 'tok': str(setx.get('tok') or '')}, separators=(',', ':')) if rows else None
    sx_j = None
    if rows:
        keep = ('k', 'v', 'd', 'ly', 't', 'ct', 'b', 'm', 'mn', 'mx', 'u', 'rule')
        sel = [{k: r.get(k) for k in keep if k in ('k', 'v', 'd') or r.get(k) is not None} for r in rows.values() if not r.get('lk') and not r.get('n')]   # nulls: the editor reads them loosely
        sx_j = json.dumps({'org': str(setx.get('org') or ''), 'edits': setx.get('edits'), 'rows': sel}, separators=(',', ':'), ensure_ascii=False).replace('<', '\\u003c')
    return {'rows': rows, 'f': facets, 'ly': layer, 'prmK': prm_k, 'note': f'<script type=application/json id=setx>{sx_j}</script>' if sx_j else None,
            'json': sx_j, 'keys': f'<script type=application/json id=setxk>{sx_k}</script>' if sx_k else None}


def filter_chips(drawn, rows, md='', e=html.escape):
    """The filter buttons over the key table: each number is the count of drawn rows a click leaves; a value no drawn row has gets no button. md: the work mode last used (kitbag.py settings mode)."""
    cnt = {}
    for r in drawn:
        for tk in {t for t in str(r.get('f') or '').split() if not t.endswith(':')}:
            cnt[tk] = cnt.get(tk, 0) + 1
    out_rows = [f"<div class=sfr data-g=mode><b class=sfl>Work mode</b><span class=sfv><span class=chip title='kitbag.py settings mode list | use &lt;name&gt; | use previous'>"
                f"{e(md) if md else 'none: keys set one by one'}</span></span></div>"] if rows else []
    for fk, label in FACETS.items():   # owner 2026-12-02: one row per facet, chips in the facet's own order, the count a muted badge
        def key(t, fk=fk):
            v = t[len(fk) + 1:]
            o = ORDER.get(fk, [])
            return (o.index(v) if v in o else 99, t)
        vs = sorted([t for t in cnt if t.startswith(f'{fk}:')], key=key)
        if vs:
            bs = ''.join(f"<button type=button class=tgk data-sf='{e(t)}' aria-pressed=false translate=no{(' title=' + chr(39) + e(NAMES[t][1]) + chr(39)) if t in NAMES else ''}>"
                         f"{e(NAMES[t][0] if t in NAMES else t[len(fk) + 1:])}<small>{cnt[t]}</small></button>" for t in vs)
            out_rows.append(f'<div class=sfr data-g={fk}><b class=sfl>{label}</b><span class=sfv>{bs}</span></div>')
    return (f"<div class=sfc role=group aria-label='Filter settings'>{''.join(out_rows)}<div class=sfr><span class=sfl></span><span class=sfv>"
             "<button type=button class='tgk sfx' data-sfx hidden>× Clear filters</button></span></div></div>") if out_rows else None


def key_rows(p, skip, tv, hm):
    """Build settings-edit rows for non-learned keys, expanding dict maps into header + per-entry rows."""
    out = []
    for r in [r for r in p['rows'].values() if not p['prmK'].get(str(r.get('k'))) and not (skip or {}).get(str(r.get('k')))]:
        lyx, hd = p['ly'](r), int(r.get('n') or 0) > 0
        n = r.get('n')
        at = util.parse_at(r.get('lt'))
        out.append({'key': str(r.get('p') or r.get('k')), 'ctx': '', 'ent': str(r.get('e') or ''), 'ek': str(r['k']) if r.get('p') else None, 'hd': hd,
                    'val': f"{n} entr{'y' if n == 1 else 'ies'}" if n is not None else tv(r.get('v')), 'dflt': tv(r.get('d')) if n is None else None,
                    'src': '' if hd else 'local config' if lyx else 'default', 'chg': hm(r.get('lt')), 'chgAt': paths.kit_stamp('stored', at) if at else '',
                    'raw': f'{n} entries' if n is not None else r.get('v'), 'why': '', 'f': p['f'](r), 'ed': not r.get('lk') and not hd, 'lk': str(r.get('lk') or ''), 'ly': lyx,
                    'ds': str(r.get('ds') or ''), 'lr': str(r.get('lr') or ''), 'ln': ''})
    return out


def supervise_settings(params=()):
    """Return effective supervise.* settings combining defaults, local overrides, and supervise.* dynamic params."""
    def js(v):
        return v if isinstance(v, (str, int, float, bool)) or v is None else json.dumps(v, separators=(',', ':'))
    out = {}
    ex = (jsonio.read_json(osp.join(paths.KITLIB, 'crafty', 'kit.example.json')) or {}).get('supervise')
    for k, v in (ex.items() if isinstance(ex, dict) else []):
        out[f'supervise.{k}'] = {'value': js(v), 'source': 'default'}
    for p in [p for p in params or [] if str(p.get('key') or '').startswith('supervise.') and str(p.get('ctx') or '') in ('', '_')]:
        s = str(p.get('source') or '')
        out[str(p['key'])] = {'value': p.get('value'), 'source': 'learned' if 'learned' in s else 'default' if s.startswith('default') else s.split(' ')[0]}
    st = config.setting('supervise', None)
    for k, v in (st.items() if isinstance(st, dict) else []):
        key, was = f'supervise.{k}', out.get(f'supervise.{k}')
        if not was:   # no sample: the params registry default
            from _kit import params as kparams
            try:
                rd = (kparams.spec(key) or {}).get('default')
            except NotImplementedError:
                rd = None
            was = {'value': rd} if rd is not None else None
        out[key] = {'value': js(v), 'source': 'local',
                    'default': was['value'] if was and str(was['value']) != str(js(v)) else None}
    return out
