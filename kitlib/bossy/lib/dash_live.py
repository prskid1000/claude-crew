"""Dashboard files and live refresh (port of bossy/lib/dash_live.py; owner 2026-12-03, disk writes; kit-admin.md
"Dashboard"): the cheap collectors both entry points share (dash_live), the local server's Runs refresh (update_dash_sections; bossy.py
supervise -Collect -Sections runs), each section's data file written only when its bytes changed (write_dash_files, sec_pack; Runs' folded
group bodies in runs-lz-<version>.js, one per group, loaded on first open: lazy_split, lz_shards, LZ_JS), the shell's boot (boot_js), the page's poll and in-place swap (live_js) and the inlined page from the files (read_dash_page: tests, checks).
Usage: imported by bossy.lib.supervise (-Collect) and supervise_resources (the report). Exit codes: collect() returns 3 = skipped.
Sections: L15-86 collect · L89-159 json · L162-431 files · L434-488 rows · L491-543 live
"""
import collections, json, os, re
import os.path as osp

from _kit import config, gate, jsonio, paths
from bossy.lib import util


# ---- collect: one code path for the sweep and the server's refresh
def dash_live():
    """Assemble live board status rows and usage runs snapshot for the dashboard."""
    keys = ('agent', 'type', 'run', 'area', 'transcript', 'joined', 'beat', 'spend', 'tool', 'session')
    from bossy.lib import usage
    return {'boardLive': [{k: b.get(k) for k in keys} for b in usage.board_live()], 'usage': usage.usage_since(usage.read_usage_result(), usage.stats_cutoff())}


def runs_sources():
    """The folders whose writes change dash_live's rows (board beats) and the owner's questions: the local server's watcher wakes its Runs gather on them."""
    return [paths.kit_path('board'), paths.kit_path('decisions')]


def _avail_gb():
    return float(gate.gate_avail_gb(gate.sys_mem()))


def collect(sections='', out=''):
    """Check collect-gate budget/skip rules (3 = skipped due to memory pressure or cooldown, None = proceed with full collect)."""
    if out:
        us = update_dash_sections(config.split_list(sections or 'runs'), out=out)
        print(us)
        return 3 if str(us).startswith('SKIP') else 0
    pressure = os.environ.get('KIT_COLLECT_PRESSURE') == '1'
    if not pressure:
        pressure = _avail_gb() < gate.keep_free_gb()
    if pressure:
        print('SKIP: memory pressure (under the gate floor)')
        return 3
    if not sections:
        return None
    us = update_dash_sections(config.split_list(sections))
    print(us)
    return 3 if str(us).startswith('SKIP') else 0


def update_dash_sections(names=('runs',), now=None, out=''):
    """Refresh dash_live metrics on the last sweep's data and render changed sections into `out`."""
    global _OUT
    names = list(names)
    pj = osp.splitext(paths.kit_path('supervise-report', create=True))[0] + '.json'
    j = jsonio.read_json(pj)
    if not isinstance(j, dict):
        return 'SKIP: no sweep data yet (bossy.py supervise writes it)'
    _OUT = osp.abspath(out) if out else ''
    r0 = {'files': 0, 'bytes': 0}
    try:
        if 'flags' in names:   # the sweep's flags, as of the sweep: the bytes move only when a question comes or goes
            r0 = write_dash_files(read_dash_json(pj), _OUT or osp.dirname(pj), only=['flags'])
        return _update_rows(j, [n for n in names if n != 'flags'], names, r0, pj, now)
    finally:
        _OUT = ''   # a long-lived server process: the next refresh writes the served files again


def _update_rows(j, rows, names, r0, pj, now):
    """update_dash_sections' other half: the sections the board feeds, as of now."""
    dl = dash_live()
    j['boardLive'] = dl['boardLive']
    left = lambda s: (jsonio.read_json(osp.join(paths.kit_path('board'), f'{s}.json')) or {}).get('status') == 'left'   # not in boardLive is no sign: a waiting agent's beat is old
    j['boardLeft'] = [a['session'] for a in j.get('agents') or [] if a and a.get('state') == 'ACTIVE' and a.get('session') and left(a['session'])]
    j.setdefault('stats', {})['usage'] = dl['usage']
    j['at'] = paths.kit_stamp('stored', now)   # in memory: the json stays the sweep's
    r = write_dash_files(j, _OUT or osp.dirname(pj), only=rows) if rows else r0
    if _OUT:
        pg = osp.join(_OUT, 'page.html')
        jsonio.write_atomic(pg, read_dash_page(osp.join(r['dir'], 'index.html')))
        return f"sections {','.join(names)}: page {pg}"
    n, b = [r[k] + (r0[k] if rows else 0) for k in ('files', 'bytes')]
    return f"sections {','.join(names)}: {n} file(s), {b} bytes written"


_OUT = ''   # update_dash_sections(out=...): no row cache, the shell written too


# ---- json: the sweep's data; its rolling parts in jsonl files
# history, stats.live and the closed flag hours grow by a line a sweep or an hour; each lives in supervise-<name>.jsonl (oldest
# first), new lines appended, rewritten once it holds as many dropped lines as kept
def dash_roll_paths():
    rd = osp.dirname(paths.kit_path('supervise-report'))
    return [osp.join(rd, f'supervise-{x}.jsonl') for x in ('history', 'live', 'flaghours')]


def read_dash_roll(d, name):
    """Read rolling dashboard rollup JSONL entries from d/name."""
    return list(jsonio.read_jsonl(osp.join(d, f'supervise-{name}.jsonl')))


def write_dash_roll(d, name, items):
    """Update rolling dashboard rollup entries, preserving the longest existing tail matching the head of `items`."""
    f = osp.join(d, f'supervise-{name}.jsonl')
    hv = [jsonio.compact(x) for x in read_dash_roll(d, name)]
    wv = [jsonio.compact(x) for x in items if x]
    m = 0
    for i in range(len(hv)):
        if not wv:
            break
        k = len(hv) - i
        if k > len(wv) or hv[i] != wv[0]:
            continue
        if all(hv[i + q] == wv[q] for q in range(1, k)):
            m = k
            break
    gone = len(hv) - m
    if gone and (not m or gone >= len(wv)):
        jsonio.write_atomic(f, ''.join(x + '\n' for x in wv))
        return
    if len(wv) > m:
        with open(f, 'a', encoding='utf-8', newline='') as fh:
            fh.write(''.join(x + '\n' for x in wv[m:]))


def read_dash_json(path):
    """Read dashboard JSON snapshot with its rolling rollup streams merged back, or None."""
    j = jsonio.read_json(path)
    if not isinstance(j, dict):
        return None
    d = osp.dirname(path)
    if osp.exists(osp.join(d, 'supervise-history.jsonl')):
        j['history'] = list(reversed(read_dash_roll(d, 'history')))
    for fn, key in (('live', 'live'), ('flaghours', 'flagHours')):
        if isinstance(j.get('stats'), dict) and osp.exists(osp.join(d, f'supervise-{fn}.jsonl')):   # the json keeps the open item
            ro = read_dash_roll(d, fn)
            op = [x for x in (j['stats'].get(key) or []) if x]
            if ro and op and jsonio.compact(ro[-1]) == jsonio.compact(op[0]):   # a crash between roll and json: once
                op = []
            j['stats'][key] = ro + op
    return j


def write_dash_json(path, j):
    """Write compact dashboard JSON snapshot without embedding usage.result or settings rows."""
    d = osp.dirname(path)
    st = j.get('stats') or {}
    fh = [x for x in (st.get('flagHours') or []) if x]
    hs = list(reversed([x for x in (j.get('history') or []) if x]))
    lv = [x for x in (st.get('live') or []) if x]
    write_dash_roll(d, 'history', hs)
    write_dash_roll(d, 'live', lv[:-1])
    write_dash_roll(d, 'flaghours', fh[:-1])
    sj = {k: v for k, v in st.items() if k not in ('usage', 'setx', 'live', 'flagHours')}
    sj['live'], sj['flagHours'] = lv[-1:], fh[-1:]
    sj['usageFile'] = re.sub(r'\.json$', '.result.json', paths.kit_path('usage-cache'))
    jw = {k: v for k, v in j.items() if k not in ('history', 'stats')}
    jw['stats'] = sj
    jsonio.write_atomic(path, jsonio.compact(jw))


# ---- files: a section's data file and the shell, written on change
def boot_js(layout):
    """Render dashboard boot JS wiring sections, tooltips, and page title; of the tabs (<!--tab:k--> .. <!--/tab-->) the open one only."""
    lj = jsonio.compact(layout).replace('<', '\\u003c')
    return ("(function(){var L=" + lj + ",S=window.KC_SEC;function ex(s){var t=s[1];return s[0].replace(/ data-ti=(\\d+)/g,function(m,i){return \" title='\"+t[+i]+\"'\"}).replace(/ data-fi=(\\d+)/g,function(m,i){return \" data-f='\"+t[+i]+\"'\"})"
            ".replace(/<td class=tds data-tx=(\\d+)><\\/td>/g,function(m,i){return '<td class=tds>'+t[+i]+'</td>'})"
            ".replace(/\\uE000(\\d+)\\uE001/g,function(m,n){return new Array(+n+1).join('<i></i>')})}"
            "L=L.replace(/<!--tab:(\\w+)-->([\\s\\S]*?)<!--\\/tab-->/g,function(m,k,h){return !window.KC_TAB||k==KC_TAB?h:''});document.write(L.replace(/<!--kc:(\\w+)-->/g,function(m,n){return S[n]?ex(S[n]):\"<p class='m kc-miss'>\"+n+\": no data yet (the next sweep writes it)</p>\"}));"
            "var k=document.getElementById('kc-title');if(k)document.title=k.textContent;window.KC_EX=ex})();" + LZ_JS)


def sec_pack(html):
    """ConvertTo-KitSecPack: tooltips and facet tokens into one map (title='x' -> data-ti=<n>, data-f -> data-fi), a repeated table text cell into the same map
    (<td class=tds>x</td> -> data-tx=<n>: Settings' per-scope rows), idle heat cell runs -> U+E000 n U+E001."""
    ix, tl = {}, []

    def at(v):
        if v not in ix:
            ix[v] = len(tl)
            tl.append(v)
        return ix[v]
    h = re.sub(r" (title|data-f)='([^']{24,})'", lambda m: f" data-{'ti' if m.group(1) == 'title' else 'fi'}={at(m.group(2))}", html)
    rep = collections.Counter(re.findall(r'<td class=tds>([^<]{24,})</td>', h))
    h = re.sub(r'<td class=tds>([^<]{24,})</td>', lambda m: f'<td class=tds data-tx={at(m.group(1))}></td>' if rep[m.group(1)] > 1 else m.group(0), h)
    h = re.sub(r'(?:<i></i>){2,}', lambda m: f'{len(m.group(0)) // 7}', h)
    return {'h': h, 't': tl}


LAZY = ('runs',)   # sections whose folded groups load on first open (<name>-lz-<version>.js): Runs was 4.4 MB, mostly folded rows
LAZY_MIN = 2000   # a smaller folded body stays inline


def lazy_split(html, min_len=LAZY_MIN):
    """Each folded row group's body (div class 'rgg ... cl' with data-g, after its first row) -> (html with the body left
    out: data-lz=1 on the group, <!--lz--> where the body was, {gid: body}); nested folded groups split the same way."""
    out, st, bodies, pos = [[]], [], {}, 0
    for m in re.finditer(r'<div\b[^>]*>|</div>', html):
        out[-1].append(html[pos:m.start()])
        pos, t = m.end(), m.group(0)
        if t != '</div>':
            g = re.match(r"<div class='rgg\b[^']*\bcl'[^>]* data-g='([^']+)'", t)
            if st and st[-1][0] == 'lz':   # a folded group's first child: its row, kept inline
                st[-1][0] = 'row'
            st.append(['lz', g.group(1), len(out[-1])] if g else ['div'])
            out[-1].append(t)
            continue
        fr = st.pop() if st else ['div']
        if fr[0] == 'lzb':
            body = ''.join(out.pop())
            if len(body) >= min_len:
                out[-1][fr[2]] = out[-1][fr[2]].replace(' data-g=', ' data-lz=1 data-g=', 1)
                bodies[fr[1]] = body
                body = '<!--lz-->'
            out[-1].append(body)
        out[-1].append(t)
        if fr[0] == 'div' and st and st[-1][0] == 'row':   # the row closed: the rest is the body
            st[-1][0] = 'lzb'
            out.append([])
    out[-1].append(html[pos:])
    while len(out) > 1:   # unbalanced html: keep every byte
        tail = ''.join(out.pop())
        out[-1].append(tail)
    return ''.join(out[0]), bodies


def lz_text(sk, bodies):
    """A lazy file's text kcLz(<sk>-lz-<version>, {gid: packed body}, tooltips, version) and its version (a hash of the bodies)."""
    gids = list(bodies)
    lz = sec_pack('\x00'.join(bodies[g] for g in gids))
    t = f"{jsonio.compact(dict(zip(gids, lz['h'].split(chr(0)))))},{jsonio.compact(lz['t'])}"
    v = paths.hash_text(t)[:10]
    t = t.replace(' data-lz=1 data-g=', f' data-lz={v} data-g=')   # nested groups carry it too
    return f'kcLz({jsonio.compact(f"{sk}-lz-{v}")},{t},{jsonio.compact(v)})', v


def lz_shards(sk, html, bodies):
    """One lazy file per folded group body, named by its version (nested versions inside, so a change moves its parents' small shells
    too): a live tick rewrites only the groups that changed (one runs-lz.js was 5 MB a tick) -> (html with versions, {file name: text})."""
    files, ver = {}, {}

    def mark(b):
        return re.sub(r" data-lz=1 data-g='([^']+)'", lambda m: f" data-lz={version(m.group(1))} data-g='{m.group(1)}'" if m.group(1) in bodies else m.group(0), b)

    def version(g):
        if g not in ver:
            txt, ver[g] = lz_text(sk, {g: mark(bodies[g])})
            files[f'{sk}-lz-{ver[g]}.js'] = txt
        return ver[g]
    return mark(html), files


def lazy_fill(html, bodies):
    """lazy_split undone: each <!--lz--> gets its group's body back (nested too)."""
    if not bodies:
        return html
    rx = re.compile(r" data-lz=\w+ data-g='([^']*)'(.*?)<!--lz-->", re.S)
    fill = lambda h: rx.sub(lambda m: f" data-g='{m.group(1)}'{m.group(2)}{fill(bodies.get(m.group(1), ''))}", h)
    return fill(html)


LZ_JS = r"""(function(){var d=document,Z={},W={};window.kcLz=function(n,m,t,v){Z[n]=[m,t,v];var p=W[n]||[];W[n]=0;p.forEach(function(f){f()})};
function sn(g){var s=g.closest('details.sec');return s?s.id.slice(4):''}
function key(g){return sn(g)+'-lz-'+g.getAttribute('data-lz')}
function need(n,f){if(Z[n])return f(0);if(W[n])return W[n].push(f);W[n]=[f];var s=d.createElement('script');s.src='/supervise-data/'+n+'.js';s.onerror=function(){var p=W[n]||[];W[n]=0;p.forEach(function(c){if(c.e)c.e()})};d.head.appendChild(s)}
function every(s,f){var k={};s.querySelectorAll('.rgg[data-lz]').forEach(function(g){k[key(g)]=1});var a=Object.keys(k),c=a.length,got=0,bad=0;if(!c)return f(0);
 a.forEach(function(n){var cb=function(x){if(x!==0)got=1;if(--c==0)(bad&&f.e?f.e:f)(got?undefined:0)};cb.e=function(){bad=1;cb()};need(n,cb)})}
function rs(x){var v=null;try{v=localStorage.getItem('kc-'+x.dataset.g)}catch(e){}if(v===null)return;x.classList.toggle('cl',v=='1');var b=x.querySelector(':scope>.gk .rtg,:scope>.gk .rgb');if(b)b.setAttribute('aria-expanded',v!='1')}window.kcFold=rs;
function put(g,all){var z=Z[key(g)],h=z&&z[2]==g.getAttribute('data-lz')?z[0][g.dataset.g]:null;if(!g.hasAttribute('data-lz'))return;g.removeAttribute('data-lz');
 g.insertAdjacentHTML('beforeend',h==null?"<p class='m kc-miss' style='grid-column:1/-1'>newer data: reload the page</p>":KC_EX([h,z[1]]));g.querySelectorAll('.rgg[data-g]').forEach(rs);
 if(!all)g.querySelectorAll('.rgg[data-lz]:not(.cl)').forEach(function(x){fill(x)});if(window.kcKb)kcKb()}
function fill(g,all){var c=function(){put(g,all)};c.e=c;need(key(g),c)}
function deep(s,f,got,bad){var c=function(a){if(a!==0)got=1;[].slice.call(s.querySelectorAll('.rgg[data-lz]')).forEach(function(x){if(x.hasAttribute('data-lz'))put(x,1)});
 if(s.querySelector('.rgg[data-lz]'))return deep(s,f,got,bad);(bad&&f.e?f.e:f)(got?undefined:0)};c.e=function(){bad=1;c()};every(s,c)}
d.addEventListener('click',function(x){var b=x.target.closest('.rtg,.rgb'),g=b&&b.closest('.rgg');if(g&&g.hasAttribute('data-lz'))fill(g)},true);
var q;function fq(){q=d.getElementById('q');if(!q||!q.value)return;var g=d.querySelector('.rgg[data-lz]'),n=g&&sn(g),s=d.getElementById('sec-'+n);if(g)deep(s,function(a){if(a!==0)q.dispatchEvent(new Event('input'))})}
window.uiOpen=function(n){n=String(n).replace(/^sec-/,'');var s=d.getElementById('sec-'+n);if(!s)return Promise.resolve('no section sec-'+n);s.open=true;if(!s.querySelector('.rgg[data-lz]'))return Promise.resolve('');
 return new Promise(function(ok){var t=setTimeout(function(){ok(n+'-lz-*.js did not load in 10 s')},10000),cb=function(){clearTimeout(t);ok('')};
 cb.e=function(){clearTimeout(t);ok(n+'-lz-*.js failed to load')};try{deep(s,cb)}catch(e){clearTimeout(t);ok('lazy fill failed: '+e)}})};
d.addEventListener('input',function(x){if(x.target.id=='q')fq()},true);d.addEventListener('DOMContentLoaded',function(){d.querySelectorAll('.rgg[data-lz]:not(.cl)').forEach(function(g){fill(g)});fq()})})()"""


def dash_shell():
    """Build the local dashboard HTML shell served at `/` (kitbag_serve.py SHELL)."""
    return osp.join(osp.dirname(paths.kit_path('supervise-report', create=True)), 'supervise-data', 'index.html')


def write_dash_files(j, d, only=()):
    """Write a dashboard section file and shell HTML only when bytes changed -> `{files, bytes, dir}` (`only` filters sections)."""
    from bossy.lib import dash_page, supervise
    if not only or 'flags' in only:
        j = supervise.dash_flags(j)
    fmt = dash_page.format_supervise_html
    from crafty.lib import wt_pool
    lane = wt_pool.lane_text
    pages = {}
    pt = fmt(j, pages, parts=True, only=list(only))
    dd = osp.join(d, 'supervise-data')
    os.makedirs(dd, exist_ok=True)
    w = {'n': 0, 'b': 0}

    def put(f, txt):
        by = txt.encode('utf-8')
        if osp.exists(f):
            with open(f, 'rb') as fh:
                if fh.read() == by:
                    return
        jsonio.write_atomic(f, txt)
        w['n'] += 1
        w['b'] += len(by)
    for sk, html in pt['secs'].items():
        html = lane(html)
        shards = None
        if sk in LAZY:   # the bodies first: a page that loads the new section finds its groups
            html, shards = lz_shards(sk, *lazy_split(html))
            for f, txt in shards.items():
                if not osp.isfile(osp.join(dd, f)):   # named by its version: an unchanged group's file is never read or rewritten
                    put(osp.join(dd, f), txt)
        tm = sec_pack(html)
        put(osp.join(dd, f'{sk}.js'), f"kcSec({jsonio.compact(sk)},{jsonio.compact(tm['h'])},{jsonio.compact(tm['t'])})")
        if shards is not None:   # after the section: a page still on the old one reloads a group it cannot fill
            for f in os.listdir(dd):
                if re.fullmatch(rf'{re.escape(sk)}-lz(-\w+)?\.js', f) and f not in shards:
                    try:
                        os.remove(osp.join(dd, f))
                    except OSError:
                        pass
    put(osp.join(dd, 'index.html'), lane(pt['shell']))   # every refresh: a kit update's CSS / JS reaches the page with its new sections
    if not only or _OUT:
        for f in os.listdir(dd):   # a section the shell no longer loads
            if f.endswith('.js') and re.sub(r'-lz(-\w+)?$', '', f[:-3]) not in pt['names']:
                try:
                    os.remove(osp.join(dd, f))
                except OSError:
                    pass
    rpd = osp.join(d, 'supervise-runs')   # a run's step table, linked from its row
    os.makedirs(rpd, exist_ok=True)
    for rk, html in pages.items():
        put(osp.join(rpd, f'{rk}.html'), lane(html))   # an ended run's page: written once
    if not only:
        for f in os.listdir(rpd):   # runs no longer shown
            if f.endswith('.html') and f[:-5] not in pages:
                try:
                    os.remove(osp.join(rpd, f))
                except OSError:
                    pass
    return {'files': w['n'], 'bytes': w['b'], 'dir': dd}


def unpack_sec(text):
    """A section file's text (kcSec(name, html, tooltips)) -> (name, html with tooltips and idle cells back) or None."""
    m = re.match(r'^kcSec\(("(?:[^"\\]|\\.)*"),("(?:[^"\\]|\\.)*"),(\[.*\])\)$', text or '', re.S)
    if not m:
        return None
    t = json.loads(m.group(3))
    h = re.sub(r' data-(ti|fi)=(\d+)', lambda x: f" {'title' if x.group(1) == 'ti' else 'data-f'}='{t[int(x.group(2))]}'", json.loads(m.group(2)))
    h = re.sub(r'<td class=tds data-tx=(\d+)></td>', lambda x: f'<td class=tds>{t[int(x.group(1))]}</td>', h)
    return json.loads(m.group(1)), re.sub('(\\d+)', lambda x: '<i></i>' * int(x.group(1)), h)


def unpack_lz(text):
    """A lazy file's text (kcLz(name, {gid: body}, tooltips)) -> (name, {gid: body with tooltips and idle cells back}) or None."""
    if not (text or '').startswith('kcLz(') or not text.endswith(')'):
        return None
    try:
        dec, i, parts = json.JSONDecoder(), 5, []
        for _ in range(3):
            o, i = dec.raw_decode(text, i)
            parts.append(o)
            i += 1
    except ValueError:
        return None
    n, bodies, t = parts
    gids = list(bodies)   # one unpack for all: the bodies share one tooltip map
    hs = unpack_sec(f"kcSec({jsonio.compact(n)},{jsonio.compact(chr(0).join(bodies[g] for g in gids))},{jsonio.compact(t)})")[1].split(chr(0))
    return n, dict(zip(gids, hs))


def secs_with_lazy(get, names):
    """{section: html with its lazy bodies back} via get(<file name>) -> text or None (a folder or the served page)."""
    out = {}
    for n in names:
        x = unpack_sec(get(f'{n}.js') or '')
        if x:
            bodies, todo, seen = {}, [x[1]] if n in LAZY else [], set()
            while todo:   # one file per group: its nested groups' versions sit in its body
                for v in re.findall(r' data-lz=(\w+) data-g=', todo.pop()):
                    lz = None if v in seen else unpack_lz(get(f'{n}-lz-{v}.js') or '')
                    seen.add(v)
                    if lz:
                        bodies.update(lz[1])
                        todo += lz[1].values()
            out[x[0]] = lazy_fill(x[1], bodies)
    return out


def read_dash_secs(dd=None):
    """{section: its html} from the section files (lazy bodies back in place)."""
    dd = dd or osp.dirname(dash_shell())
    get = lambda f: jsonio.read_text(osp.join(dd, f)) if osp.isfile(osp.join(dd, f)) else None
    return secs_with_lazy(get, [f[:-3] for f in os.listdir(dd) if f.endswith('.js') and not re.search(r'-lz(-\w+)?$', f[:-3])])


def sec_fields(html):
    """The fields a section renders: data-f / data-mk keys, tile captions, heat row names (lower case)."""
    import html as hl
    norm = lambda s: re.sub(r'\s+', ' ', hl.unescape(re.sub(r'<small>.*?</small>|<[^>]+>', '', s))).strip().lower()
    out = {f'key:{m}' for m in re.findall(r"data-(?:f|mk)='?([\w.:-]+)", html)}
    out |= {f'tile:{norm(m)}' for m in re.findall(r"<div class='tl[^>]*>.*?</b><span>(.*?)</span>", html, re.S)}
    out |= {f'row:{norm(m)}' for m in re.findall(r'<span class=gn[ >](.*?)</span>', html, re.S)}
    return {x for x in out if not x.endswith(':')}


def section_dupes(secs):
    """The dashboard's each-fact-once check (owner 2026-12-05): [(field, [sections])] for a field 2+ sections render."""
    by = {}
    for name, html in (secs or {}).items():
        for f in sec_fields(str(html or '')):
            by.setdefault(f, []).append(name)
    return sorted((f, sorted(n)) for f, n in by.items() if len(n) > 1)


def read_dash_page(html=None):
    """Reconstruct the full dashboard HTML string from its shell layout and unpacked section files."""
    html = html or dash_shell()
    sh = jsonio.read_text(html)
    sec = read_dash_secs(osp.dirname(html))
    mm = re.search(r'var L=("(?:[^"\\]|\\.)*")', sh)
    lay = json.loads(mm.group(1)) if mm else ''
    body = re.sub(r'<!--kc:(\w+)-->', lambda x: sec.get(x.group(1), ''), lay)
    return re.sub(r"(?s)<noscript>This page.*?var k=document.getElementById\('kc-title'\);if\(k\)document.title=k.textContent(?:;window\.KC_EX=ex)?\}\)\(\).*?</script>", lambda _m: body, sh)


# ---- rows: ended runs' rendered rows and step tables, kept between renders (<cache>/runs-rows.jsonl, one {k, h} line per block)
def open_dash_row_cache():
    """Open-KitDashRowCache."""
    if _OUT:
        raise RuntimeError('render to a folder: no row cache')
    f = osp.join(paths.kit_path('cache', create=True), 'runs-rows.jsonl')
    c = {'f': f, 'h': {}, 'n': 0, 'used': set(), 'add': []}
    try:
        os.remove(osp.splitext(f)[0] + '.json')   # the old whole-file cache
    except OSError:
        pass
    if osp.exists(f):
        for ln in open(f, encoding='utf-8', errors='replace'):
            ln = ln.rstrip('\r\n')
            if not ln:
                continue
            c['n'] += 1
            try:
                o = json.loads(ln)
                c['h'][str(o.get('k'))] = str(o.get('h'))
            except ValueError:
                pass
    return c


def dash_row_key(text):
    return paths.hash_text(text)


def dash_row(c, text):
    """Look up pre-rendered HTML for dashboard row text, or None to render via add_dash_row."""
    k = dash_row_key(text)
    c['used'].add(k)
    return c['h'].get(k)


def add_dash_row(c, text, html):
    """Cache rendered HTML row keyed by dash_row_key(text)."""
    k = dash_row_key(text)
    c['used'].add(k)
    c['h'][k] = html
    c['add'].append(jsonio.compact({'k': k, 'h': html}))
    return html


def save_dash_row_cache(c, full=False):
    """Save-KitDashRowCache: full = Runs was rendered, so unused lines may go."""
    live = [k for k in c['used'] if k in c['h']]
    gone = c['n'] + len(c['add']) - len(live)
    if full and gone > 0 and gone >= len(live):
        jsonio.write_atomic(c['f'], ''.join(jsonio.compact({'k': k, 'h': c['h'][k]}) + '\n' for k in live))
        return
    if c['add']:
        with open(c['f'], 'a', encoding='utf-8', newline='') as fh:
            fh.write(''.join(x + '\n' for x in c['add']))


# ---- live: the served page's event stream (GET /events) and in-place swap (kit-admin.md "Dashboard")
LIVE_JS = r"""(function(){var d=document,c=d.getElementById('lvs'),a=d.getElementById('age');if(!c||!a)return;var t0=window.KC_T0||Date.now(),rs=Math.max(5,+c.dataset.rs||30)*1e3,tm,es=null,gone=0,fails=0,ok=Date.now(),sw=0,pend=0,sg=0,fo=0,at0=a.dataset.at,nx=d.getElementById('nx');
function kcT(s){var t=new Date(s);return ('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2)}
function kcHm(s){var t=new Date(s);return isNaN(t)?'':'as of '+(t.toDateString()!=new Date().toDateString()?t.toDateString().slice(4,10)+' ':'')+kcT(s)}
function kcState(n,ok,at,hb,rs,st){return n-ok>3*rs+1e4?'the dashboard server did not answer since '+kcT(ok):(st!=null?st:n-new Date(at)>2*hb*6e4)?'server up, last data '+kcT(at)+' (older than 2 x '+hb+' min heartbeat)':''}
function kcMine(s){var o={},n;for(n in s)if(!window.KC_T||n=='head'||KC_T[KC_TAB].indexOf(n)>=0)o[n]=s[n];return o}   // the open tab's sections: another tab loads its own when it opens
function kcChip(){if(fails)return;var w=kcState(Date.now(),ok,sw&&sw.at?sw.at:at0,sw?sw.hb:+a.dataset.next||15,rs,sw?sw.stale:null);c.hidden=!(w||pend);a.hidden=!!w;c.textContent=w?'stale':pend?'new data':'';c.className='chip warn';
 c.title=w?'stale: '+w:pend?'newer data is ready: auto-refresh is off or a field is being edited; reload to show it':''}   // owner 2026-12-05: no 'live' chip; the updated chip is the one status, this one only says stale / new data / offline
function kcHead(s){if(!s||!s.at)return;a.dataset.at=s.at;if(s.nextMin)a.dataset.next=s.nextMin;var dn=s.osNext?(new Date(s.osNext)-new Date(s.at))/6e4:s.nextMin;if(nx&&dn){nx.dataset.dn=dn;nx.dataset.due=kcT(new Date(s.at).getTime()+dn*6e4)}if(window.kcU)kcU()}
function kcAsOf(ck,at){[].forEach.call(d.querySelectorAll('details.sec>summary>.asof'),function(s){var n=s.parentNode.parentNode.id.slice(4);s.textContent=kcHm(ck&&(ck[n]||n=='internals'&&ck.trends)||at)})}
function kcNewer(sec,t0){for(var n in sec)if(sec[n]&&sec[n][0]/1e6>t0)return n;return ''}
kcAsOf(null,at0);setInterval(function(){kcChip();if(pend&&!kcBusy())kcSwap()},1e4);   // a held swap runs once the page is free again
function kcBusy(){return !window.kcAr||!kcAr()||!!d.querySelector('dialog[open],tr.ed,#tip.pin:not([hidden])')||!!(d.activeElement&&d.activeElement.matches('input,textarea,select'))}
function kcDraw(j){sw=j.sweep||0;ok=Date.now();kcHead(sw);kcAct(j.act);var nw=kcNewer(kcMine(j.sections||{}),t0);pend=!!nw;if(!nw)kcAsOf(j.checked,at0);kcChip();
 if(nw&&!kcBusy())return kcSwap()}
function kcAct(n){var h=d.querySelector('header.top a[href="#sec-flags"]');if(n==null||!h)return;h.textContent=n?n+(n==1?' needs':' need')+' action':'nothing needs action';h.className='chip '+(n?'lv ACT':'ok');d.title=d.title.replace(/ \u00b7 \d+ ACT$/,'')+(n?' \u00b7 '+n+' ACT':'')}   // the header follows the Now list on every tab
function kcSig(){return window.AbortSignal&&AbortSignal.timeout?AbortSignal.timeout(rs):null}
window.kcSwap=kcSwap;function kcSwap(f){if(f)fo=1;if(gone)return Promise.resolve();if(sg)return sg;return sg=fetch('/',{cache:'no-store',signal:kcSig()}).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(h){sg=0;if(gone||!fo&&kcBusy())return;
  if(window.kcTipOff)kcTipOff();kcKeep();kcShut();gone=1;for(var i=setTimeout(function(){},0);i>0;i--){clearTimeout(i);clearInterval(i)}d.open();d.write(h);d.close()},function(x){sg=fo=0;throw x})}
function kcDown(){c.hidden=false;a.hidden=true;c.textContent='offline';c.className='chip warn';c.title='the last data: the dashboard server is down (the kit starts it again)'}
function kcWait(rs,fails){return rs*Math.min(10,Math.pow(2,fails))}
function kcShut(){clearTimeout(tm);if(es)es.close();es=null}
function kcOpen(){clearTimeout(tm);if(gone||d.hidden||es||!window.EventSource)return;es=new EventSource('/events');es.onmessage=function(m){fails=0;try{kcDraw(JSON.parse(m.data))}catch(x){}};
 es.addEventListener('ping',function(){fails=0;ok=Date.now();kcChip()});es.onerror=function(){if(gone)return;fails++;kcDown();if(es&&es.readyState===2){es=null;tm=setTimeout(kcOpen,kcWait(rs,fails))}}}
d.addEventListener('visibilitychange',function(){if(d.hidden)kcShut();else kcOpen()});kcOpen()})();"""


def live_js():
    """Return live dashboard auto-refresh JavaScript snippet."""
    return LIVE_JS


def served_dupes(url):
    """section_dupes on the section files a served dashboard (http://127.0.0.1:<port>/) loads."""
    import urllib.request
    base = re.match(r'http://127\.0\.0\.1:\d+/', url).group(0)
    get = lambda p: urllib.request.urlopen(base + p, timeout=30).read().decode('utf-8')   # param-ok: hang bound

    def get_f(f):
        try:
            return get(f'supervise-data/{f}')
        except OSError:   # no lazy file: nothing folded was big enough
            return None
    from bossy.lib import dash_tabs
    return section_dupes(secs_with_lazy(get_f, ['head'] + [n for k, _, _ in dash_tabs.TABS for n in dash_tabs.files(k)]))


if __name__ == '__main__':   # kitbag.py ui-check: python -X utf8 -m bossy.lib.dash_live dupes <served url> -> one JSON line [[field, [sections]]]
    import sys
    if sys.argv[1:2] != ['dupes'] or len(sys.argv) != 3:
        print('usage: -m bossy.lib.dash_live dupes <url>', file=sys.stderr)
        sys.exit(2)
    print(json.dumps(served_dupes(sys.argv[2])))
