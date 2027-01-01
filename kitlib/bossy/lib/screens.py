"""screens.py: the recorder of the dashboard's "Test screens": a tile per agent with a test browser or phone, live and the last 60
minutes, from this process's memory only (no picture ever on disk).

  python -X utf8 kitlib/bossy/lib/screens.py run      # the recorder in the foreground (kick, called by the dashboard server, starts it detached)
  python -X utf8 kitlib/bossy/lib/screens.py status   # UP, screens, MB held, the last fault | DOWN (exit 1)
  python -X utf8 kitlib/bossy/lib/screens.py stop     # ends it; its history is lost

Exit codes: 0 ok, 1 down, 2 usage error. The design (owner 2026-12-28):
- Parts: the recorder, one per machine, on 127.0.0.1 and a free port; every request but /health needs the key in <runtime>/cache/
  screens.json (its only file). The dashboard server starts it when a screen exists (kick) and hands on /api/screens, /api/screen,
  /api/screen-picture (kitbag_serve.py: peer, Host, Origin and Sec-Fetch-Site checked; no key reaches the browser). screens.js:
  tiles and one player for live and history. find() looks every 2 s: pokey's tab registry, the phone leases.
- View only, and a test is not disturbed: an own CDP connection per tab. Chrome sends a picture only on a change, at most
  three ahead of our answers, and we answer once a second, twice for the screen in the player. No clip, focus, resize, emulation or input. Each test tab
  has its own window (pokey/lib/browser.py own_window_page): Chrome draws a back tab only when somebody watches. A thread per screen,
  every wait bounded: a lost or slow screen is a gap, nothing waits for us. A popup a test opens is not shown.
- Phones: screencap straight to memory (adb exec-out), shrunk with Pillow; only while somebody looks, the page says so.
- Memory: dashboard.screenHistoryMB for all screens; over it the oldest picture of the agent that holds most goes. Under the kit's
  floor (gate.keep_free_gb) nothing is recorded and the oldest is thinned; the page says so.
- A late answer (a loaded PC) keeps the last tiles, here and on the page, with a few words in the section's title (down_doc); no tile text
  is read during a request: the loop reads them (facts).
- Kept over a dashboard restart. Lost: PC restart, the recorder's end, a new VERSION. It ends itself with nothing live and nothing kept.
- Passwords (class Fields, watch_tab): a picture is kept only when no password-like field showed its text, came, went or changed
  its type, and none was typed into, in the SETTLE s before it or by the read after it; a sign-in page with a frame we cannot read: none. A phone: none while the kit signs in.
  Not covered: a password printed as ordinary text, or typed on a phone by an agent itself; a field in a closed shadow root, or in
  another site's frame on a page whose address does not look like a sign-in; a value a script sets and clears between two reads.
- Times: start and usual end only, the page counts. Checks: the evidence files' times and results.json. Usual time: the plan's figure
  when it rests on history, a check's median of earlier runs on its screen; else "no usual time yet".
- Not shown: a browser the kit's session script did not start (an agent's own Chrome, Firefox and WebKit engines), an iPhone.

Sections: L51-170 store · L173-366 browser · L369-435 phone · L438-578 who · L581-633 finder · L636-679 answers · L682-862 process"""
import base64, collections, contextlib, glob, hashlib, io, json, os, re, secrets, socket, struct, subprocess, sys, threading, time
import os.path as osp

if __name__ == '__main__':
    sys.path.insert(0, osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
from _kit import paths
from _kit.jsonio import read_json, write_atomic
from _kit.params import param

KEEP = 3600.0        # s of history (owner 2026-12-28: "one hour")
PACE, PACE_OPEN, PACE_PHONE = 1.0, 0.5, 1.5   # s between pictures of a screen: always, open in the player, a phone
SETTLE = 1.0         # s: Chrome stamps a picture when it is sent, not when it was drawn; a loaded PC draws late
WAIT = 2.0           # s: the longest any browser answer is waited for
SIDE, QUALITY = 960, 45
LOOK = 5.0           # s after the last request in which somebody still looks
VERSION = 2          # of the answers and the privacy rules: another number in a running recorder -> kick restarts it (its history is lost)
IDLE_END = 600.0     # s without a live screen and with nothing kept: the recorder ends


# ---- store: the pictures of all screens under one cap
class Screen:
    """One agent's browser or phone: its pictures (time in ms, JPEG), the recorded stretches and marks; every change under LOCK."""

    def __init__(self, sid, kind, agent):
        self.id, self.kind, self.agent, self.who = sid, kind, agent, {}
        self.pics, self.size, self.spans, self.marks = collections.deque(), 0, [], []
        self.start = self.end = now_ms()
        self.state, self.why, self.page, self.open, self.src, self.thread, self.quit = 'away', '', '', 0.0, None, None, None
        self.cut = False   # hidden since the last stretch: the next picture starts a new one

    def add(self, jpeg, t=None):
        t = t or now_ms()
        with LOCK:
            if self.pics and self.pics[-1][1] == jpeg:
                return
            if self.pics and t <= self.pics[-1][0]:
                t = self.pics[-1][0] + 1
            self.pics.append((t, jpeg))
            self.size += len(jpeg)
            fit()

    def alive(self, t=None):
        """The picture is known to be the screen's now: the recorded stretch grows, or a new one starts after a gap."""
        t = t or now_ms()
        with LOCK:
            if self.spans and not self.cut and t - self.spans[-1][1] <= 4000:
                self.spans[-1][1] = t
            else:
                self.spans.append([t, t])
                self.cut = False
            self.end = t

    def gap(self, state, why):
        """No picture from here on, and the reason: the tile's words and a mark at the gap's start."""
        with LOCK:
            if (self.state, self.why) != (state, why) and self.spans:
                self.marks.append({'t': self.spans[-1][1], 'kind': 'gap', 'label': why})
            self.state, self.why = state, why
            self.cut = self.cut or state == 'hidden'

    def live(self):
        """The picture shown is the screen's now."""
        with LOCK:
            self.state, self.why = 'live', ''
        self.alive()

    def moved(self, path):
        """Another page: a mark."""
        if path != self.page:
            with LOCK:
                self.page = path
                self.marks.append({'t': now_ms(), 'kind': 'page', 'label': path[:120]})

    def drop(self):
        self.size -= len(self.pics.popleft()[1])


LOCK = threading.RLock()
SCREENS = {}         # id -> Screen
LOOKED = [0.0]       # when the page last asked for the tiles
MEM = {'low': False, 'since': 0, 'thinned': False, 'free': 0.0}


def now_ms():
    return int(time.time() * 1000)


def cap_bytes():
    return float(param('dashboard.screenHistoryMB')) * 2 ** 20


def fit(cap=None):
    """Hold the cap: over it, the oldest picture of the screen that holds most goes, never a screen's newest one."""
    cap = cap_bytes() if cap is None else cap
    total = sum(s.size for s in SCREENS.values())
    while total > cap:   # flow: bounded: each pass drops one picture or ends
        big = max((s for s in SCREENS.values() if len(s.pics) > 1), key=lambda s: s.size, default=None)
        if not big:
            break
        n = big.size
        big.drop()
        total -= n - big.size


def oldest(s, now=None):
    """The first moment of s that can be played: its first kept picture, at most KEEP before now (ms), else its start."""
    return max(s.pics[0][0], (now or now_ms()) - int(KEEP * 1000)) if s.pics else s.end


def expire(t=None):
    """Drop what is older than KEEP, and a screen that ended that long ago."""
    now = t or now_ms()
    t = now - int(KEEP * 1000)
    with LOCK:
        for s in list(SCREENS.values()):
            while len(s.pics) > 1 and s.pics[1][0] <= t:   # flow: bounded by the pictures kept; the last one before t still shows at t
                s.drop()
            first = max(t, oldest(s, now))   # one clock reading: a second one cut the first kept picture off
            s.spans = [[max(a, first), b] for a, b in s.spans if b > first]
            s.marks = [m for m in s.marks if m['t'] >= first]
            if s.end < t and (s.state == 'ended' or not s.thread):   # one still leased has a thread: it stays
                del SCREENS[s.id]


def memory_look(free=None, floor=None):
    """The kit's keep-free floor: under it nothing is recorded and a tenth of the history goes, oldest first, each look."""
    from _kit import gate
    free = gate.gate_avail_gb(gate.sys_mem()) if free is None else free
    floor = gate.keep_free_gb() if floor is None else floor
    with LOCK:
        low = free < floor + (0.5 if MEM['low'] else 0)   # half a GB of room before it goes on: no flicker at the edge
        if low and not MEM['low']:
            MEM.update(since=now_ms(), thinned=False)
        MEM.update(low=low, free=round(free, 1))
        if low:
            had = sum(s.size for s in SCREENS.values())
            fit(had * 0.9)
            MEM['thinned'] = MEM['thinned'] or sum(s.size for s in SCREENS.values()) < had
    return low


# ---- browser: an own CDP connection per tab, standard library only
class Cdp:
    """A bounded DevTools connection to one page: a wait over its time raises TimeoutError and loses no byte."""

    def __init__(self, port, tid):
        self.s = socket.create_connection(('127.0.0.1', int(port)), WAIT)
        self.buf, self.n, self.events, self.part = b'', 0, collections.deque(), b''
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(f'GET /devtools/page/{tid} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                       f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
        end = time.time() + WAIT
        while b'\r\n\r\n' not in self.buf:   # flow: bounded by WAIT
            self._more(end)
        head, self.buf = self.buf.split(b'\r\n\r\n', 1)
        if b' 101 ' not in head.split(b'\r\n')[0]:
            raise OSError(head.split(b'\r\n')[0].decode('latin-1'))

    def _more(self, end):
        left = end - time.time()
        if left <= 0:
            raise TimeoutError
        self.s.settimeout(left)
        d = self.s.recv(1 << 18)
        if not d:
            raise OSError('closed')
        self.buf += d

    def _frame(self):
        """One whole frame off the buffer -> (final, opcode, data), None while it is not all there."""
        b = self.buf
        if len(b) < 2:
            return None
        n, at = b[1] & 127, 2
        if n > 125:
            at = 4 if n == 126 else 10
            if len(b) < at:
                return None
            n = int.from_bytes(b[2:at], 'big')
        if len(b) < at + n:
            return None
        self.buf = b[at + n:]
        return b[0] & 128, b[0] & 15, b[at:at + n]

    def recv(self, wait):
        end = time.time() + wait
        while True:   # flow: bounded by wait (_more raises)
            f = self._frame()
            if f is None:
                self._more(end)
            elif f[1] == 8:
                raise OSError('closed')
            elif f[1] < 3:
                self.part += f[2]
                if f[0]:
                    d, self.part = json.loads(self.part), b''
                    return d

    def post(self, method, **params):
        self.n += 1
        d = json.dumps({'id': self.n, 'method': method, 'params': params}).encode()
        n, mask = len(d), os.urandom(4)
        head = bytes([129, 128 | n]) if n < 126 else bytes([129, 254]) + struct.pack('>H', n)
        self.s.settimeout(WAIT)
        self.s.sendall(head + mask + bytes(c ^ mask[i & 3] for i, c in enumerate(d)))
        return self.n

    def call(self, method, **params):
        i, end = self.post(method, **params), time.time() + WAIT
        while True:   # flow: bounded by WAIT (recv raises)
            r = self.recv(max(0.0, end - time.time()))
            if r.get('id') == i:
                if 'error' in r:
                    raise ValueError(str(r['error'])[:200])
                return r['result']
            if 'method' in r:
                self.events.append(r)

    def event(self, wait):
        return self.events.popleft() if self.events else self.recv(wait)

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


# runs in a world of its own beside the page's scripts, reads only: [changes, a password shows its text or may, the path without its query].
# changes: how often a password-like field changed its type, came, went or was typed into since the world was made, open shadow roots too; it starts at a
# random number: a new page's world can have the old one's id
FIELDS = r'''(()=>{const P=/pass(?!eng|ed|ing|age|ive|port)|pwd|secret/i,L=/log-?in|sign-?in|auth|sso/i,T=/^(hidden|checkbox|radio|submit|button)$/;
const like=i=>!T.test(i.type)&&(i.type==='password'||P.test([i.name,i.id,i.autocomplete,i.placeholder,i.getAttribute('formcontrolname'),
i.getAttribute('aria-label'),...[...(i.labels||[])].map(l=>l.textContent)].join(' ')));
if(globalThis.kitN===undefined){globalThis.kitN=Math.floor(Math.random()*2**40);const roots=new WeakSet(),
one=e=>{if(e.nodeName==='INPUT')return like(e);if(!e.shadowRoot)return false;kitWatch(e.shadowRoot);return scan(e.shadowRoot)},
scan=x=>{let f=x.nodeType===1&&one(x);if(x.querySelectorAll)for(const e of x.querySelectorAll('*'))if(one(e))f=true;return f},
mo=new MutationObserver(ms=>{let f=false;for(const m of ms)if(m.type==='attributes')f=m.target.nodeName==='INPUT'||f;else for(const x of [...m.addedNodes,...m.removedNodes])f=scan(x)||f;if(f)kitN++});
globalThis.kitWatch=r=>{if(roots.has(r))return;roots.add(r);mo.observe(r,{subtree:true,childList:true,attributes:true,attributeFilter:['type']});
r.addEventListener('input',e=>{const i=e.composedPath()[0];if(i.nodeName==='INPUT'&&i.type!=='password'&&like(i))kitN++},true);if(scan(r)||r.nodeType===9)kitN++}}
const look=d=>{kitWatch(d);for(const e of d.querySelectorAll('*')){if(e.shadowRoot&&look(e.shadowRoot))return true;
if(e.nodeName==='INPUT'&&e.value&&e.type!=='password'&&like(e))return true;
if(e.nodeName==='IFRAME'){let f=null;try{f=e.contentDocument}catch(x){}if(f?look(f):L.test(location.href)&&e.offsetWidth>40&&e.offsetHeight>20)return true}}return false};
const shown=look(document);return JSON.stringify([globalThis.kitN,shown,location.pathname+location.hash.split('?')[0]])})()'''


class Fields:
    """The page's password fields, read in a world of our own; a new page: a new world."""

    def __init__(self, c):
        self.c, self.ctx = c, None

    def read(self):
        """(world and changes, no password in clear text, path)"""
        for _ in range(3):
            try:
                if self.ctx is None:
                    f = self.c.call('Page.getFrameTree')['frameTree']['frame']['id']
                    self.ctx = self.c.call('Page.createIsolatedWorld', frameId=f, worldName='kit-screens')['executionContextId']
                r = self.c.call('Runtime.evaluate', expression=FIELDS, returnByValue=True, timeout=1000, contextId=self.ctx)
                n, shown, path = json.loads(r['result']['value'])
                return (self.ctx, n), not shown, path
            except (ValueError, KeyError):   # the page moved on: its world is gone
                self.ctx = None
        raise OSError('no page to read')


def watch_tab(s, port, tid, quit_):
    """One tab's pictures until it closes or quit_ is set. Each one is read on arrival, only its answer waits for the pace; it is kept
    when no password showed its text, and no such field changed, between the read before it was taken and the read after it.
    Chrome sends three pictures without an answer, then drops every change and never sends the last one: more than one waiting: a new start,
    which sends the screen as it is now."""
    c = None
    try:
        c = Cdp(port, tid)
        page = Fields(c)
        seen, clear, path = page.read()
        read_at, due, owed, lost = time.time(), 0.0, collections.deque(), True
        risk = read_at   # nobody watched the fields before this: the first picture may be an old one
        cast(c)
        while not quit_.is_set() and not MEM['low']:   # flow: as long as the tab is open; a closed one raises OSError
            if owed and time.time() >= due:
                if len(owed) > 1:
                    recast(c, owed)
                else:
                    c.post('Page.screencastFrameAck', sessionId=owed.popleft())
                due = time.time() + (PACE_OPEN if time.time() - s.open < LOOK else PACE)
            try:
                e = c.event(max(0.01, min(0.5, due - time.time())) if owed else 0.5)
            except TimeoutError:
                e = {}
            pic = e['params'] if e.get('method') == 'Page.screencastFrame' else None
            if not pic and time.time() - read_at <= (0.5 if lost else 2):   # after a dropped picture: back soon
                continue
            before, was, old = read_at, clear, seen
            seen, clear, path = page.read()
            read_at = time.time()
            if quit_.is_set() or MEM['low']:
                break
            if not (was and clear and seen == old):
                risk = read_at
            at = float(pic['metadata'].get('timestamp') or 0) if pic else read_at
            safe = at >= risk + SETTLE
            if pic:
                owed.append(pic['sessionId'])
                if safe and at >= before:
                    s.add(base64.b64decode(pic['data']), int(at * 1000))
                lost = not (safe and at >= before)
            elif lost and safe and read_at >= due:   # the page stands still since the dropped picture: ask for a new one
                recast(c, owed)
                due = read_at + (PACE_OPEN if read_at - s.open < LOOK else PACE)
            if not clear:
                lost = True
                s.gap('hidden', 'Signing in: the picture is hidden')
            elif s.pics and not lost:
                s.live()
            elif lost and s.state == 'live' and now_ms() - s.end > 4000:
                s.gap('away', 'The page changes too fast to check it for passwords')
            s.moved(path)
    except (OSError, ValueError, KeyError):   # TimeoutError is an OSError; the finder tries again
        if not quit_.is_set():
            s.gap('away', 'The page is too busy to show, or it closed')
    finally:
        if c:
            c.close()


def cast(c):
    c.post('Page.startScreencast', format='jpeg', quality=QUALITY, maxWidth=SIDE, maxHeight=SIDE)


def recast(c, owed):
    c.post('Page.stopScreencast')
    cast(c)
    owed.clear()


# ---- phone: adb straight to memory
def adb(serial, *args, wait=5):
    from pokey.lib.ui_android import adb_path
    r = subprocess.run([adb_path(), '-s', serial, *args], capture_output=True, timeout=wait)
    if r.returncode:
        raise OSError((r.stderr or b'').decode('utf-8', 'replace').strip()[:120] or 'adb failed')
    return r.stdout


def small(png):
    """A phone's PNG as a small JPEG; without Pillow the PNG itself."""
    try:
        from PIL import Image
    except ImportError:
        return png
    im = Image.open(io.BytesIO(png)).convert('RGB')
    im.thumbnail((SIDE, SIDE))
    out = io.BytesIO()
    im.save(out, 'JPEG', quality=QUALITY)
    return out.getvalue()


def login_mark(serial):
    """The file that stands while the kit types a sign-in on this phone (pokey/lib/users.py ui_login)."""
    return osp.join(paths.kit_path('cache'), 'ui-login-' + re.sub(r'\W', '_', serial))


def signing_in(serial):
    for f in (login_mark(serial), login_mark('')):   # a sign-in with no serial set may type on any phone
        with contextlib.suppress(OSError):
            if time.time() - os.stat(f).st_mtime < 300:
                return True
    return False


def watch_phone(s, serial, quit_):
    """One phone's pictures while somebody looks; asleep, locked, signing in or gone: the reason instead."""
    seen, free_at, state_at, why = b'', 0.0, 0.0, ''
    while not quit_.is_set() and not MEM['low']:   # flow: as long as the lease stands
        if time.time() - max(LOOKED[0], s.open) > LOOK:
            s.gap('away', 'Phones are recorded only while this page is open')
            quit_.wait(1)
            continue
        t0 = time.time()
        try:
            if signing_in(serial):
                free_at = time.time() + 3   # the last typed letter stands about 1.5 s
            if time.time() < free_at:
                s.gap('hidden', 'Signing in: the picture is hidden')
            else:
                if t0 - state_at > 5:
                    d = adb(serial, 'shell', 'dumpsys power | grep mWakefulness=; dumpsys window | grep -E "mDreamingLockscreen|isKeyguardShowing|mShowingLockscreen"').decode('utf-8', 'replace')
                    state_at = t0
                    why = 'The phone is asleep' if re.search(r'mWakefulness=(Asleep|Dozing)', d) else 'The phone is locked' if re.search(r'(mDreamingLockscreen|isKeyguardShowing|mShowingLockscreen)=true', d) else ''
                if why:
                    s.gap('away', why)
                else:
                    png, t = adb(serial, 'exec-out', 'screencap', '-p'), now_ms()
                    if png and not signing_in(serial):   # an empty answer waits for its turn like a picture: asked again at once, it kept a core busy
                        h = hashlib.sha1(png).digest()
                        if h != seen:
                            s.add(small(png), t)
                            seen = h
                        s.live()
        except (OSError, subprocess.TimeoutExpired):
            s.gap('away', 'The phone does not answer')
        quit_.wait(max(0.2, PACE_PHONE - (time.time() - t0)))


# ---- who: agent id -> name, run, task, checks and usual times
_FILES = {}          # path -> (mtime, data): a file is read again only when it changed


def cached(path, read=read_json):
    try:
        m = os.stat(path).st_mtime_ns
    except OSError:
        return None
    if path not in _FILES or _FILES[path][0] != m:
        try:
            _FILES[path] = (m, read(path))
        except (OSError, ValueError):
            return None
    return _FILES[path][1]


def ms(stamp):
    from _kit import clock
    t = clock.parse(stamp or '')
    return int(t.timestamp() * 1000) if t else None


def like(check):
    """What makes two checks alike: the screen they test (its route when it names one)."""
    t = str(check.get('screen') or '')
    m = re.search(r'\((/[^)\s]*)', t)
    return (m.group(1) if m else t).strip().lower()


def evidence(folder, after=0):
    """{check id: [first, last]} (ms) by the evidence files `<code>-<check>_<nn>_...`; and the folder's first file time; files before `after` (ms) left out."""
    out, first = {}, None
    for d in ('evidence', 'shots'):
        try:
            es = list(os.scandir(osp.join(folder, d)))
        except OSError:
            continue
        for e in es:
            t = int(e.stat().st_mtime * 1000)
            if t < after:
                continue
            first = min(first or t, t)
            m = re.match(r'[^-_]+-([A-Za-z]+\d+[a-z]?)_\d+_', e.name)
            if m:
                a = out.setdefault(m.group(1), [t, t])
                a[0], a[1] = min(a[0], t), max(a[1], t)
    return out, first


def took(folder, after=0):
    """[(check id, from, to)] in the order the checks ended: each one from the end of the one before to its own last evidence."""
    ev, first = evidence(folder, after)
    out, at = [], first
    for cid, (_, b) in sorted(ev.items(), key=lambda x: x[1][1]):
        out.append((cid, at, b))
        at = b
    return out


_USUAL = {'at': 0.0, 'by': {}}


def usual():
    """{like(check): median ms} from the finished test runs still on disk; read again every 10 minutes."""
    import statistics
    if time.time() - _USUAL['at'] > 600:
        by = {}
        for f in glob.glob(osp.join(paths.kit_path('work'), 'qa-runs', '*', '*', 'results.json')):
            r = cached(f)
            checks = {str(c.get('id')): c for c in (r.get('checks') if isinstance(r, dict) else None) or [] if isinstance(c, dict)}
            _FILES.pop(f, None)   # not kept: hundreds of old files
            for cid, a, b in took(osp.dirname(f)):
                k = like(checks.get(cid) or {})
                if k and checks[cid].get('result') in ('PASS', 'PASS_WITH_NOTE', 'FAIL') and 0 < b - a < 36e5:
                    by.setdefault(k, []).append(b - a)
        _USUAL.update(at=time.time(), by={k: int(statistics.median(v)) for k, v in by.items() if len(v) > 1})
    return _USUAL['by']


def boards():
    """{agent: its newest board row}, one pass for all screens: a pass per screen took 3 to 6 s for 77 screens and 2,320 rows."""
    out = {}
    for f in glob.glob(osp.join(paths.kit_path('work'), 'board', '*.json')):
        r = cached(f)
        a = r.get('agent') if isinstance(r, dict) else None
        if a and (a not in out or str(r.get('joined') or '') > str(out[a].get('joined') or '')):
            out[a] = r
    return out


def who(agent, rows):
    """The words of one agent's screen: name, run, task, current check, start, usual end, finished checks; rows: boards()."""
    code, _, run = agent.partition('@')
    code = code.rpartition(':')[2]
    out = {'name': code if run else agent, 'run': run, 'task': '', 'check': '', 'since': None, 'until': None, 'steps': [], 'total': 0}
    folder = osp.join(paths.kit_path('work'), 'qa-runs', run, code) if run else ''
    row = rows.get(agent)
    if run and osp.isdir(folder):
        out['name'] = 'Tester ' + code
        after = (ms((row or {}).get('joined')) or 0) - 3 * 3600000   # a run name used again: older files are an earlier round's; 3 h: a tester that joins again after a stop keeps its checks
        checks = {str(c.get('id')): c for c in (cached(osp.join(folder, 'results.json')) or {}).get('checks') or [] if isinstance(c, dict)}
        plan = next((t for t in (cached(osp.join(paths.kit_path('work'), 'qa-runs', run, 'plan.json')) or {}).get('tasks') or [] if t.get('code') == code), {})
        med = _USUAL['by']   # read by the loop: a request never waits for it
        for cid, a, b in took(folder, after):
            c = checks.get(cid) or {}
            r = str(c.get('result') or '')
            out['steps'].append({'id': cid, 'name': cid + (' ' + re.sub(r'\s*\(/.*\)', '', str(c['screen'])) if c.get('screen') else ''), 'from': a, 'to': b,
                                 'res': r if r and r != 'PENDING' else 'DONE', 'usual': med.get(like(c)) if c else None})
        out['total'] = len(checks) or int(plan.get('checks') or 0)
        out['since'] = evidence(folder, after)[1]
        if out['since'] and 'history' in str(plan.get('basis') or '') and plan.get('p50'):
            out['until'] = out['since'] + int(float(plan['p50']) * 60000)
        done = {s['id'] for s in out['steps']}
        nxt = next((c for i, c in checks.items() if i not in done and c.get('result') in (None, '', 'PENDING')), None)
        out['check'] = f"{nxt.get('id')} {re.sub(r'[ ]*[(]/.*[)]', '', str(nxt.get('screen') or ''))}".strip() if nxt else ''
        out['task'] = f"{len(done)} of {out['total']} checks finished" if out['total'] else ''
    if row:
        out['run'] = out['run'] or str(row.get('run') or '')
        out['task'] = out['task'] or str(row.get('subject') or '')
        out['since'] = out['since'] or ms(row.get('joined'))
    return out


def words(s, rows):
    """One screen's words and when they were read; a file that cannot be read costs this screen's words only."""
    try:
        w = who(s.agent, rows)
    except Exception as e:
        MEM['fault'] = f'{s.agent}: {type(e).__name__}: {e}'[:200]
        w = s.who or {'name': s.agent, 'run': '', 'task': '', 'check': '', 'since': None, 'until': None, 'steps': [], 'total': 0}
    return {**w, 'at': time.time()}


def facts():
    """The loop's read of every tile's words; a screen that ended: once a minute."""
    rows = None
    for s in list(SCREENS.values()):
        if time.time() - s.who.get('at', 0) > (60 if s.state == 'ended' else 3):
            rows = boards() if rows is None else rows
            s.who = words(s, rows)


# ---- finder: which tab or phone each agent has now
def tabs():
    """{agent: (when, port, tab id, target)}: each agent's newest open tab in the kit's browsers (pokey/lib/browser.py's registry)."""
    from _kit.proc import pid_alive
    ports, out = read_json(paths.kit_path('browser-ports')) or {}, {}
    for f in glob.glob(osp.join(paths.kit_path('sessions'), 'tabs-*.json')):
        reg = cached(f) or {}
        port = ports.get(reg.get('_key'))
        for tid, t in reg.items():
            if port and isinstance(t, dict) and t.get('agent') and (t['agent'] not in out or t.get('at', 0) > out[t['agent']][0]) and pid_alive(t.get('pid') or 0):
                out[t['agent']] = (t.get('at', 0), port, tid, reg['_key'])
    return out


def phones():
    """{agent: (lane, serial)} of the leased phones."""
    out = {}
    for f in glob.glob(osp.join(paths.kit_path('phones'), '*.json')):
        d = cached(f) or {}
        if d.get('serial') and d.get('agent') not in (None, '', '__stopping__') and not re.fullmatch(r'[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}', str(d['serial'])):   # that form: an iPhone
            out[d['agent']] = (d.get('lane') or d['serial'], d['serial'])
    return out


def find():
    """One look: a screen per agent and kind, its thread on the agent's newest tab or phone; an agent without one: its screen ends."""
    want = {}
    for a, (_, port, tid, key) in tabs().items():
        want[a + '|browser'] = ('browser', a, (port, tid), key.replace('|', ' · '))
    for a, (lane, serial) in phones().items():
        want[a + '|phone'] = ('phone', a, (serial,), str(lane))
    for sid, (kind, agent, src, where) in want.items():
        with LOCK:
            s = SCREENS.get(sid) or SCREENS.setdefault(sid, Screen(sid, kind, agent))
        s.where = where
        if MEM['low']:
            s.gap('paused', 'Not recording: this PC is low on memory')
            continue
        if s.src == src and s.thread and s.thread.is_alive():
            continue
        if s.quit:
            s.quit.set()
        s.src, s.quit = src, threading.Event()
        s.thread = threading.Thread(target=watch_tab if kind == 'browser' else watch_phone, args=(s, *src, s.quit), daemon=True)
        s.thread.start()
    for sid, s in list(SCREENS.items()):
        s.gone = 0 if sid in want else getattr(s, 'gone', 0) or now_ms()
        if s.gone:
            if s.quit:
                s.quit.set()
            left = now_ms() - s.gone
            s.gap('ended' if left > 180000 else 'away', '' if left > 180000 else 'No page open right now')   # a tester opens a tab per step
    return len(want)


# ---- answers: what the page asks for
def row(s):
    """One tile's facts, as the loop last read them; only a screen it has not read yet waits for its files."""
    s.who = s.who or words(s, boards())
    w = s.who
    since = min(x for x in (w['since'], s.start) if x)
    where = getattr(s, 'where', '')
    nameless = re.fullmatch(r'pid-\d+', w['name'])   # a browser no agent named: its site and login say what it is
    return {'id': s.id, 'kind': s.kind, 'name': f'Test {s.kind}' if nameless else w['name'], 'run': w['run'], 'task': w['task'] or (where if nameless else ''), 'check': w['check'], 'where': where,
            'since': since, 'until': w['until'], 'start': oldest(s), 'end': s.end, 'state': s.state, 'why': s.why, 'last': s.pics[-1][0] if s.pics else 0,
            'done': [x['res'] for x in w['steps']], 'total': w['total']}


def note():
    if MEM.get('updated') and time.time() - MEM['updated'] < KEEP:
        return f"The history before {time.strftime('%H:%M', time.localtime(MEM['updated']))} was cleared by a kit update."
    if MEM['low']:
        return (f"Recording stopped at {time.strftime('%H:%M', time.localtime(MEM['since'] / 1000))}: this PC is short of memory. It goes on by itself."
                + (' The oldest pictures were dropped.' if MEM['thinned'] else ''))
    return ''


def screens_doc():
    LOOKED[0] = time.time()
    order = {'live': 0, 'hidden': 0, 'away': 0, 'paused': 0, 'ended': 1}
    ss = sorted(SCREENS.values(), key=lambda s: (order[s.state], s.start))
    return {'now': now_ms(), 'note': note(), 'screens': [row(s) for s in ss if s.pics or s.state != 'ended']}


def screen_doc(sid, after=0):
    s = SCREENS.get(sid)
    if not s:
        return None
    s.open = time.time()
    r = row(s)
    with LOCK:
        return {'now': now_ms(), 'oldest': oldest(s), 'times': [t for t, _ in s.pics if t > after], 'spans': [list(x) for x in s.spans],
                'marks': list(s.marks), 'steps': [x for x in s.who['steps'] if x['to'] >= oldest(s)], 'screen': r}


def picture(sid, t):
    s = SCREENS.get(sid)
    with LOCK:
        return next((b for x, b in reversed(s.pics) if x == t), None) if s else None


# ---- process: one recorder, its loop, start, stop
def state_file():
    return osp.join(paths.kit_path('cache'), 'screens.json')


def ask(path, wait=3.0):
    """(code, content type, body) of the recorder's answer; None when it is down."""
    import http.client
    st = read_json(state_file()) or {}
    if not st.get('port'):
        return None
    c = http.client.HTTPConnection('127.0.0.1', int(st['port']), timeout=wait)
    try:
        c.request('GET', path, headers={'X-Kit-Key': str(st.get('key') or '')})
        r = c.getresponse()
        return r.status, r.getheader('Content-Type') or 'text/plain', r.read()
    except (OSError, http.client.HTTPException):
        return None
    finally:
        c.close()


def alive():
    """The recorder's process runs, also while it answers late."""
    from _kit.proc import pid_alive
    st = read_json(state_file()) or {}
    return bool(st.get('pid')) and pid_alive(st['pid'], st.get('start'))


def up():
    from _kit.net import server_alive
    return server_alive(read_json(state_file()) or {})


def kick(spawn):
    """The dashboard server's look: a screen to record and no recorder, or one of another VERSION -> spawn(command). True when it started one."""
    living = alive()
    old = living and (read_json(state_file()) or {}).get('version') != VERSION
    if living and not old:
        DOWN[0] = START[0] = 0.0
        return False
    if not (tabs() or phones()) or not living and time.time() - START[0] < 90:   # param-ok: a slow start writes its state late
        return False
    START[0] = time.time()
    if old:
        ask('/stop')
        for _ in range(100):
            if not alive():
                break
            time.sleep(0.1)
    DOWN[0] = DOWN[0] or time.time()
    spawn([sys.executable, '-X', 'utf8', osp.abspath(__file__), 'run', *(['updated'] if old else [])])
    return True


DOWN = [0.0]         # in the dashboard server: since when a needed recorder is down
START = [0.0]        # in the dashboard server: when it last started one that has not shown itself yet
LAST = {'at': 0.0, 'body': b''}   # in the dashboard server: the recorder's last tiles


def down_doc():
    """The tiles' answer while the recorder gives none. It runs: its last tiles stay, `slow` (words for the title) after 10 s. It is gone and
    needed: the last tiles for 30 s more, then only the reason. No test browser or phone: none."""
    living, need, age = alive(), bool(tabs() or phones()), time.time() - LAST['at']
    old = json.loads(LAST['body']) if LAST['body'] and (living or need and age < 30) else {}
    if living:
        say = f"updating is slow, last at {time.strftime('%H:%M:%S', time.localtime(LAST['at']))}" if old else 'updating is slow'
        return {'now': now_ms(), 'note': old.get('note') or ('' if old.get('screens') or old and not need else 'Looking for test browsers and phones'), 'slow': say if age > 10 else '', 'screens': old.get('screens', [])}
    old = old if old.get('screens') else {}   # an empty last answer says nothing about a browser opened since
    why = '' if not need else 'The recorder does not start (kitlib/bossy/lib/screens.py run shows why)' if DOWN[0] and time.time() - DOWN[0] > 30 else 'The recorder is starting'
    return {'now': now_ms(), 'note': old.get('note', why), 'slow': why if old else '', 'screens': old.get('screens', [])}


def server(key):
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            code, ctype, body = 200, 'application/json', None
            if u.path == '/health':
                body = {'ok': True, 'pid': os.getpid()}
            elif not secrets.compare_digest(self.headers.get('X-Kit-Key', ''), key):
                code, body = 403, {'error': 'no key'}
            elif u.path == '/status':   # not a look: no phone records for it
                body = {'pid': os.getpid(), 'screens': {s.id: s.state for s in SCREENS.values()}, 'pictures': sum(len(s.pics) for s in SCREENS.values()),
                        'MB': round(sum(s.size for s in SCREENS.values()) / 2 ** 20, 1), 'low': MEM['low'], 'fault': MEM.get('fault', '')}
            elif u.path == '/screens' and not MEM.get('found'):   # before its first look it cannot say that nothing runs
                code, body = 503, {'error': 'the first look is not done'}
            elif u.path == '/screens':
                body = screens_doc()
            elif u.path == '/screen':
                body = screen_doc(q.get('id', ''), int(q.get('after') or 0))
            elif u.path == '/picture':
                body = picture(q.get('id', ''), int(q.get('t') or 0))
                ctype = 'image/png' if body and body[:4] == b'\x89PNG' else 'image/jpeg'
            elif u.path == '/stop':
                body = {'stopped': True}
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            if body is None:
                code, ctype, body = 404, 'application/json', {'error': 'not kept'}
            body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            for k, v in {'Content-Type': ctype, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store'}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
    srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
    srv.daemon_threads = True
    return srv


def loop(srv, over):
    """Every 2 s: memory, screens, age; ends the recorder when nothing is live or kept (at once when its own code changed)."""
    code, busy, looked = os.stat(__file__).st_mtime, time.time(), 0.0
    while not over.is_set():   # flow: runs for the recorder's life; it ends itself below
        try:
            if time.time() - looked > 10:
                looked = time.time()
                memory_look()
            if find() or any(len(s.pics) for s in SCREENS.values()):
                busy = time.time()
            MEM['found'] = True
            expire()
            usual()
            facts()
            if time.time() - busy > (5 if os.stat(__file__).st_mtime != code else IDLE_END):
                return srv.shutdown()
        except Exception as e:   # one bad look never ends the recording; status shows it
            MEM['fault'] = f'{type(e).__name__}: {e}'[:200]
        over.wait(2)


def run():
    from _kit.clock import stamp
    from _kit.locks import os_hold
    from _kit.proc import pid_start
    lock = os_hold(state_file()[:-len('.json')] + '.lock')
    if lock is None:
        print('UP (one per machine)')
        return 0
    key = secrets.token_hex(16)
    srv, over = server(key), threading.Event()
    write_atomic(state_file(), json.dumps({'pid': os.getpid(), 'start': pid_start(os.getpid()), 'port': srv.server_port, 'key': key, 'version': VERSION, 'started': stamp()}))
    look = threading.Thread(target=loop, args=(srv, over), daemon=True)
    look.start()
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        over.set()
        look.join(5)
        srv.server_close()
        os.remove(state_file())
        lock.close()
    return 0


def main(argv):
    verb = argv[0] if len(argv) == 1 else ''
    if verb == 'run' or argv == ['run', 'updated']:   # updated: kick replaced a recorder of another VERSION
        MEM['updated'] = time.time() if len(argv) == 2 else 0
        return run()
    if verb == 'status':
        r = ask('/status') if up() else None
        print('UP ' + r[2].decode('utf-8') if r else 'DOWN')
        return 0 if r else 1
    if verb == 'stop':
        r = ask('/stop')
        print('stopped' if r else 'DOWN')
        return 0 if r else 1
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
