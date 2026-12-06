"""Dashboard files and live refresh (port of bossy/lib/dash_live.py; owner 2026-12-03, disk writes; kit-admin.md
"Dashboard"): the cheap collectors both entry points share (dash_live), the local server's Runs refresh (update_dash_sections; bossy.py
supervise -Collect -Sections runs), each section's data file written only when its bytes changed (write_dash_files, sec_pack), the
shell's boot (boot_js), the page's poll and in-place swap (live_js) and the inlined page from the files (read_dash_page: tests, checks).
Usage: imported by bossy.lib.supervise (-Collect) and supervise_resources (the report). Exit codes: collect() returns 3 = skipped.
Sections: L15 collect · L100 json · L182 files · L303 rows · L359 live
"""
import json, os, re
import os.path as osp

from _kit import config, jsonio, paths
from bossy.lib import util


# ---- collect: one code path for the sweep and the server's refresh
def _js(o):
    """ConvertTo-Json -Compress (one JSON form for the files); a datetime or date a source hands over is its ISO text."""
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=_iso)


def _iso(v):
    if hasattr(v, 'isoformat'):   # datetime, date, time: the page's Date() reads ISO
        return v.isoformat()
    raise TypeError(f'Object of type {type(v).__name__} is not JSON serializable')


def dash_live():
    """Get-KitDashLive: the live board rows and the usage pass result (the Runs section)."""
    board = util.need('bossy.lib.usage:board_live')
    sel, res, cut = (util.need(f'bossy.lib.usage:{x}') for x in ('usage_since', 'read_usage_result', 'stats_cutoff'))
    keys = ('agent', 'type', 'run', 'area', 'transcript', 'joined', 'beat', 'spend')
    return {'boardLive': [{k: b.get(k) for k in keys} for b in board()], 'usage': sel(res(), cut())}


def runs_sources():
    """The folders whose writes change dash_live's rows (board beats): the local server's watcher wakes its Runs gather on them."""
    return [paths.kit_path('board')]


def _avail_gb():
    mem = util._core('gate', 'sys_mem')
    avail = util._core('gate', 'gate_avail_gb')
    if mem and avail:
        return float(avail(mem()))
    import psutil
    return psutil.virtual_memory().available / 1024 ** 3


def collect(sections='', out=''):
    """Invoke-KitCollectGate (supervise -Collect): 3 = skipped (memory pressure, or the sections' own skip); None = go on with the
    full gather (no -Sections); 0 = the sections refreshed here (their line is the output). out: render into that folder (update_dash_sections)."""
    if out:
        us = update_dash_sections(config.split_list(sections or 'runs'), out=out)
        print(us)
        return 3 if str(us).startswith('SKIP') else 0
    pressure = os.environ.get('KIT_COLLECT_PRESSURE') == '1'
    if not pressure:
        try:
            pressure = _avail_gb() < float(util.need('crafty.lib.process_gates:keep_free_gb')())
        except NotImplementedError:
            pressure = False   # the gate floor not ported yet: only the env switch counts
    if pressure:
        print('SKIP: memory pressure (under the gate floor)')
        return 3
    if not sections:
        return None
    us = update_dash_sections(config.split_list(sections))
    print(us)
    return 3 if str(us).startswith('SKIP') else 0


def update_dash_sections(names=('runs',), now=None, out=''):
    """Update-KitDashSections: the last sweep's data with dash_live's values, those sections rendered and written on change. out: a
    worktree's proof (a page generator change, ui-check on live data): those sections, the shell and one inlined page.html into that
    folder; the served page's files and the row cache untouched (run with CLAUDE_RUNTIME = the live clone's runtime)."""
    global _OUT
    pj = osp.splitext(paths.kit_path('supervise-report', create=True))[0] + '.json'
    j = jsonio.read_json(pj)
    if not isinstance(j, dict):
        return 'SKIP: no sweep data yet (bossy.py supervise writes it)'
    dl = dash_live()
    j['boardLive'] = dl['boardLive']
    j.setdefault('stats', {})['usage'] = dl['usage']
    j['at'] = paths.kit_stamp('stored', now)   # in memory: the json stays the sweep's
    _OUT = osp.abspath(out) if out else ''
    try:
        r = write_dash_files(j, _OUT or osp.dirname(pj), only=list(names))
        if _OUT:
            pg = osp.join(_OUT, 'page.html')
            jsonio.write_atomic(pg, read_dash_page(osp.join(r['dir'], 'index.html')))
            return f"sections {','.join(names)}: page {pg}"
    finally:
        _OUT = ''   # a long-lived server process: the next refresh writes the served files again
    return f"sections {','.join(names)}: {r['files']} file(s), {r['bytes']} bytes written"


_OUT = ''   # update_dash_sections(out=...): no row cache, the shell written too


# ---- json: the sweep's data; its rolling parts in jsonl files
# history, stats.live and the closed flag hours grow by a line a sweep or an hour; each lives in supervise-<name>.jsonl (oldest
# first), new lines appended, rewritten once it holds as many dropped lines as kept
def dash_roll_paths():
    rd = osp.dirname(paths.kit_path('supervise-report'))
    return [osp.join(rd, f'supervise-{x}.jsonl') for x in ('history', 'live', 'flaghours')]


def read_dash_roll(d, name):
    out = []
    f = osp.join(d, f'supervise-{name}.jsonl')
    if osp.exists(f):
        for ln in open(f, encoding='utf-8', errors='replace'):
            ln = ln.strip()
            if ln:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    return out


def write_dash_roll(d, name, items):
    """Write-KitDashRoll: items = the list now, oldest first; the file's longest tail that starts items is kept, the rest appended."""
    f = osp.join(d, f'supervise-{name}.jsonl')
    hv = [_js(x) for x in read_dash_roll(d, name)]
    wv = [_js(x) for x in items if x]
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
    """Read-KitDashJson: the json with its rolls merged back; none or unreadable: None."""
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
            if ro and op and _js(ro[-1]) == _js(op[0]):   # a crash between roll and json: once
                op = []
            j['stats'][key] = ro + op
    return j


def write_dash_json(path, j):
    """Write-KitDashJson: compact, no copy of usage.result.json or the settings rows; the rolls first."""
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
    jsonio.write_atomic(path, _js(jw))


# ---- files: a section's data file and the shell, written on change
def boot_js(layout):
    """Get-KitDashBootJs: the layout with each section (a missing one says so), tooltips back from the section's map, the title."""
    lj = _js(layout).replace('<', '\\u003c')
    return ("(function(){var L=" + lj + ",S=window.KC_SEC;function ex(s){var t=s[1];return s[0].replace(/ data-ti=(\\d+)/g,function(m,i){return \" title='\"+t[+i]+\"'\"})"
            ".replace(/\\uE000(\\d+)\\uE001/g,function(m,n){return new Array(+n+1).join('<i></i>')})}"
            "document.write(L.replace(/<!--kc:(\\w+)-->/g,function(m,n){return S[n]?ex(S[n]):\"<p class='m kc-miss'>\"+n+\": no data yet (the next sweep writes it)</p>\"}));"
            "var k=document.getElementById('kc-title');if(k)document.title=k.textContent})()")


def sec_pack(html):
    """ConvertTo-KitSecPack: tooltips into one map (title='x' -> data-ti=<n>), idle heat cell runs -> U+E000 n U+E001."""
    ix, tl = {}, []

    def ti(m):
        v = m.group(1)
        if v not in ix:
            ix[v] = len(tl)
            tl.append(v)
        return f' data-ti={ix[v]}'
    h = re.sub(r" title='([^']{24,})'", ti, html)
    h = re.sub(r'(?:<i></i>){2,}', lambda m: f'{len(m.group(0)) // 7}', h)
    return {'h': h, 't': tl}


def dash_shell():
    """Get-KitDashShell: what the local server serves at / (kitbag_serve.py SHELL)."""
    return osp.join(osp.dirname(paths.kit_path('supervise-report', create=True)), 'supervise-data', 'index.html')


def write_dash_files(j, d, only=()):
    """Write-KitDashFiles: a section's file and the shell written only when their bytes changed -> {files, bytes, dir};
    only: those sections (the server's cheap refresh)."""
    fmt = util.need('bossy.lib.supervise_resources:format_supervise_html')
    lane = util.need('crafty.lib.wt_pool:lane_text')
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
        tm = sec_pack(lane(html))
        put(osp.join(dd, f'{sk}.js'), f"kcSec({_js(sk)},{_js(tm['h'])},{_js(tm['t'])})")
    if not only or _OUT:
        put(osp.join(dd, 'index.html'), lane(pt['shell']))
        for f in os.listdir(dd):   # a section the shell no longer loads
            if f.endswith('.js') and f[:-3] not in pt['names']:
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
    h = re.sub(r' data-ti=(\d+)', lambda x: f" title='{t[int(x.group(1))]}'", json.loads(m.group(2)))
    return json.loads(m.group(1)), re.sub('(\\d+)', lambda x: '<i></i>' * int(x.group(1)), h)


def read_dash_secs(dd=None):
    """{section: its html} from the section files."""
    dd = dd or osp.dirname(dash_shell())
    return dict(x for x in (unpack_sec(jsonio.read_text(osp.join(dd, f))) for f in os.listdir(dd) if f.endswith('.js')) if x)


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
    """Read-KitDashPage: the page as one string from its files (the shell's layout with each section's file unpacked)."""
    html = html or dash_shell()
    sh = jsonio.read_text(html)
    sec = read_dash_secs(osp.dirname(html))
    mm = re.search(r'var L=("(?:[^"\\]|\\.)*")', sh)
    lay = json.loads(mm.group(1)) if mm else ''
    body = re.sub(r'<!--kc:(\w+)-->', lambda x: sec.get(x.group(1), ''), lay)
    return re.sub(r"(?s)<noscript>This page.*?var k=document.getElementById\('kc-title'\);if\(k\)document.title=k.textContent\}\)\(\)</script>", lambda _m: body, sh)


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
    """Get-KitDashRow: the kept html, None = render it and add_dash_row."""
    k = dash_row_key(text)
    c['used'].add(k)
    return c['h'].get(k)


def add_dash_row(c, text, html):
    k = dash_row_key(text)
    c['used'].add(k)
    c['h'][k] = html
    c['add'].append(_js({'k': k, 'h': html}))
    return html


def save_dash_row_cache(c, full=False):
    """Save-KitDashRowCache: full = Runs was rendered, so unused lines may go."""
    live = [k for k in c['used'] if k in c['h']]
    gone = c['n'] + len(c['add']) - len(live)
    if full and gone > 0 and gone >= len(live):
        jsonio.write_atomic(c['f'], ''.join(_js({'k': k, 'h': c['h'][k]}) + '\n' for k in live))
        return
    if c['add']:
        with open(c['f'], 'a', encoding='utf-8', newline='') as fh:
            fh.write(''.join(x + '\n' for x in c['add']))


# ---- live: the served page's event stream (GET /events) and in-place swap (kit-admin.md "Dashboard")
LIVE_JS = r"""(function(){var d=document,c=d.getElementById('lvs'),a=d.getElementById('age');if(!c||!a)return;var t0=window.KC_T0||Date.now(),rs=Math.max(5,+c.dataset.rs||30)*1e3,tm,es=null,gone=0,fails=0,ok=Date.now(),sw=0,pend=0,at0=a.dataset.at,nx=d.getElementById('nx');
function kcT(s){var t=new Date(s);return ('0'+t.getHours()).slice(-2)+':'+('0'+t.getMinutes()).slice(-2)}
function kcHm(s){return isNaN(new Date(s))?'':'as of '+kcT(s)}
function kcState(n,ok,at,hb,rs,st){return n-ok>3*rs+1e4?'the dashboard server did not answer since '+kcT(ok):(st!=null?st:n-new Date(at)>2*hb*6e4)?'server up, last data '+kcT(at)+' (older than 2 x '+hb+' min heartbeat)':''}
function kcChip(){if(fails)return;var w=kcState(Date.now(),ok,sw&&sw.at?sw.at:at0,sw?sw.hb:+a.dataset.next||15,rs,sw?sw.stale:null);c.hidden=!(w||pend);c.textContent=w?'stale':pend?'new data':'';c.className='chip warn';
 c.title=w?'stale: '+w:pend?'newer data is ready: auto-refresh is off or a field is being edited; reload to show it':''}   // owner 2026-12-05: no 'live' chip; the updated chip is the one status, this one only says stale / new data / offline
function kcHead(s){if(!s||!s.at)return;a.dataset.at=s.at;if(s.nextMin)a.dataset.next=s.nextMin;var dn=s.osNext?(new Date(s.osNext)-new Date(s.at))/6e4:s.nextMin;if(nx&&dn){nx.dataset.dn=dn;nx.dataset.due=kcT(new Date(s.at).getTime()+dn*6e4)}if(window.kcU)kcU()}
function kcAsOf(ck,at){[].forEach.call(d.querySelectorAll('details.sec>summary>.asof'),function(s){var n=s.parentNode.parentNode.id.slice(4);s.textContent=kcHm(ck&&(ck[n]||n=='internals'&&ck.trends)||at)})}
function kcNewer(sec,t0){for(var n in sec)if(sec[n]&&sec[n][0]/1e6>t0)return n;return ''}
kcAsOf(null,at0);setInterval(kcChip,1e4);
function kcBusy(){return !window.kcAr||!kcAr()||!!d.querySelector('dialog[open],tr.ed')||!!(d.activeElement&&d.activeElement.matches('input,textarea,select'))}
function kcDraw(j){sw=j.sweep||0;ok=Date.now();kcHead(sw);var nw=kcNewer(j.sections||{},t0);pend=!!nw;if(!nw)kcAsOf(j.checked,at0);kcChip();
 if(nw&&!kcBusy())return kcSwap()}
function kcSig(){return window.AbortSignal&&AbortSignal.timeout?AbortSignal.timeout(rs):null}
function kcSwap(){return fetch('/',{cache:'no-store',signal:kcSig()}).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(h){if(kcBusy())return;
  if(window.kcTipOff)kcTipOff();kcKeep();kcShut();gone=1;for(var i=setTimeout(function(){},0);i>0;i--){clearTimeout(i);clearInterval(i)}d.open();d.write(h);d.close()})}
function kcDown(){c.hidden=false;c.textContent='offline';c.className='chip warn';c.title='the last data: the dashboard server is down (the kit starts it again)'}
function kcWait(rs,fails){return rs*Math.min(10,Math.pow(2,fails))}
function kcShut(){clearTimeout(tm);if(es)es.close();es=null}
function kcOpen(){clearTimeout(tm);if(gone||d.hidden||es||!window.EventSource)return;es=new EventSource('/events');es.onmessage=function(m){fails=0;try{kcDraw(JSON.parse(m.data))}catch(x){}};
 es.addEventListener('ping',function(){fails=0;ok=Date.now();kcChip()});es.onerror=function(){if(gone)return;fails++;kcDown();if(es&&es.readyState===2){es=null;tm=setTimeout(kcOpen,kcWait(rs,fails))}}}
d.addEventListener('visibilitychange',function(){if(d.hidden)kcShut();else kcOpen()});kcOpen()})();"""


def live_js():
    """Get-KitLiveJs."""
    return LIVE_JS


def served_dupes(url):
    """section_dupes on the section files a served dashboard (http://127.0.0.1:<port>/) loads."""
    import urllib.request
    base = re.match(r'http://127\.0\.0\.1:\d+/', url).group(0)
    get = lambda p: urllib.request.urlopen(base + p, timeout=30).read().decode('utf-8')
    return section_dupes(dict(x for x in (unpack_sec(get(f'supervise-data/{n}.js')) for n in re.findall(r'/supervise-data/(\w+)\.js', get(''))) if x))


if __name__ == '__main__':   # kitbag.py ui-check: python -X utf8 -m bossy.lib.dash_live dupes <served url> -> one JSON line [[field, [sections]]]
    import sys
    print(json.dumps(served_dupes(sys.argv[2]) if sys.argv[1:2] == ['dupes'] and len(sys.argv) == 3 else sys.exit('usage: -m bossy.lib.dash_live dupes <url>')))
