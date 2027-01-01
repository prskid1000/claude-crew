"""video.py: the whole video flow in one script: tester evidence links (videos, recordings, screenshots)
-> a cheap time-indexed text index + frames on demand; the vidy agent reads the keyframes and writes them back. pokey.py evidence
<verb> passes its arguments here (-Name or --name, any case):
  fetch <link> [--refresh] [--json]                                   link -> local file + sidecars (one lock per video)
  index <link> [--refresh] [--wait-minutes 30] [--lock-minutes 90] [--no-transcript] [--agent a] [--json]
                                                  fetch, detect, transcribe (local-stt lease + memory gate), vision, build
  read-chunk <key> [<start> <end>] [--at mm:ss --window s] [--around-error] [--frames 3] [--size 1280] [--item <task>]
                                                  that window's text + JPEG frames for the Read tool
  frames <key> [--segment n]                      the detector's keyframes vidy has not read: batches, segments
  write-vision <key> --file <items.json> [--model m] [--tokens n]    vidy's screen text -> vision.json, index rebuilt, logged
  doc <key> --file <analysis.json> [--item <task>] [--mr <url>] [--prose-ok "<why>"]   vidy's analysis doc (video_doc.py): rendered with
                                                  keyframe screenshots, published (media.vidy.docTarget), linked (media.vidy.attach)
  status [<key or link>]                          the local-stt lease, a video's folders
  feedback <key> --file <verify.json>             vidy's verify phase: labels, feedback rows, the corpus (perfect -> passed)
  label <key> · verify <key> [--tokens n] [--tune] · tune [--max-evals 12] [--space <json | file>]   the oracle, script feedback, a parameter search
  bench [--key k] [--names a,b] [--no-crf36] [--no-corpus] [--record] [--json]
                                                  the detector gate: synthetic clips + crf-36 variants + the cached corpus
  Stages alone: select <link> · detect|transcribe|vision|build <key> · needs <key> transcribe · window <start> <end>
  --duration <s> [--at t --window s] (tests) · paths <key>.
In: kit.local.json `media` (pokey media.md), yt-dlp, ffmpeg + ffprobe, OpenCV, python -X utf8 (lib/media_grab.py: headless grabs), gws,
env JIRA_*, CLAUDE_AGENT. Out: text, JSON, files under <runtime>/cache/media/<key>/. Exit codes: 0 ok · 1 problem (unreadable
link, busy, stage failed) · 2 usage.
Sections: L42-127 config · L129-428 fetchers · L430-453 probe · L455-461 parts · L463-591 transcribe · L593-705 vision ·
  L707-833 index · L835-918 read · L920-1052 verbs · L1054-1208 cli
"""
import base64, contextlib, hashlib, http.client, importlib.machinery, json, math, os, re, shutil, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
import os.path as osp

PIPE = 4   # bump when a stage's output changes: old indexes are rebuilt
HERE = osp.dirname(osp.abspath(__file__))
KIT = osp.dirname(osp.dirname(HERE))
sys.path[:0] = [p for p in (osp.join(KIT, 'kitlib'), osp.join(KIT, 'kitlib', 'bossy')) if p not in sys.path]   # a script has kitlib/pokey only; the parts import kitbag
from _kit import locks, net   # noqa: E402
from _kit.os_ import agent_id   # noqa: E402
from _kit.config import effective, merge_config as merge   # noqa: E402
from _kit.jsonio import read_json as load_json, write_atomic   # noqa: E402
from _kit.paths import kit_path   # noqa: E402
from _kit.proc import run_exe   # noqa: E402
UA ='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36'
ERR_RE = re.compile(r"(?i)\b(error|exception|failed|failure|invalid|not found|denied|forbidden|unauthori[sz]ed|time[d ]?out|crash\w*|unable|cannot|can't|wrong|went wrong|(?:http|status|code)\s*[:=]?\s*[45]\d\d)\b")   # a bare 3-digit number is an id or amount, not a status

# ---- config: kit.local.json media + defaults
DEFAULTS = (load_json(osp.join(KIT, 'kitlib', 'crafty', 'kit.example.json'), {}) or {})['_defaults']['media']   # the one home of the media defaults (settings-keys.md "media")

def media_config(kit=None):
    """`media` of every layer over DEFAULTS; KIT_MEDIA_CONFIG (a JSON file: tests, a one-off run) on top; a live models.override names vidy's model."""
    conf = effective(kit or KIT)
    cfg = merge(DEFAULTS, conf.get('media') or {})
    if os.environ.get('KIT_MEDIA_CONFIG'):
        cfg = merge(cfg, load_json(os.environ['KIT_MEDIA_CONFIG'], {}) or {})
    if (conf.get('models') or {}).get('override'):   # segment vidys follow the owner's dated override (bossy budget: the one reader)
        from bossy.lib.budget import model_override
        if ov := model_override():
            cfg['vidy'] = dict(cfg['vidy'], model=ov['model'])
    return cfg

CFG = media_config()

def cache_root():
    """Return the root directory for cached fetched media and evidence indexes."""
    return kit_path('media')

def norm_link(link):
    """Normalize a media URL or local/file:// path for stable cache key hashing."""
    link = link.strip().strip('"\'')
    if link.lower().startswith('file://'):
        link = urllib.parse.unquote(urllib.parse.urlparse(link).path).lstrip('/') if os.name == 'nt' else urllib.parse.unquote(urllib.parse.urlparse(link).path)
    if not re.match(r'(?i)^https?://', link) and osp.exists(link):
        link = osp.normcase(osp.abspath(link))
    return link

def key_of(link):
    n = norm_link(link)   # a local file is keyed by its bytes and events sidecar: a copy of an indexed video is not indexed again
    if osp.isfile(n):
        side = f_file(n, '')['sidecars'].get('events')
        n = sha_file(n) + (sha_file(side) if side else '')
    return hashlib.sha256(n.encode('utf-8')).hexdigest()[:16]

def key_dir(key):
    return osp.join(cache_root(), key)

def sha_file(p):
    """Compute SHA-256 hex digest of file p."""
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()

def ix_dir(key):
    """Return versioned index directory path for fetched media key, or None if not fetched."""
    f = load_json(osp.join(key_dir(key), 'fetch.json'))
    if not f or not f.get('sha'):
        return None
    st = {k: {x: y for x, y in CFG[k].items() if x not in ('baseUrl', 'ramGB', 'maxConcurrent', 'timeoutSec')
              and not (x in ('silenceDb', 'mutedDb') and y == DEFAULTS['stt'][x])} for k in ('detect', 'chunk', 'stt')}   # at default: the old index keys
    st['vidy'] = {'segmentSec': CFG['vidy']['segmentSec']}   # vidy's model and batch never re-index
    return osp.join(key_dir(key), f"v{PIPE}-{f['sha'][:12]}-{hashlib.sha1(json.dumps(st, sort_keys=True).encode()).hexdigest()[:6]}")

def save_json(p, o):
    """JSON value o to file p (write_atomic: temp + replace)."""
    write_atomic(p, json.dumps(o, indent=1, ensure_ascii=False))

def run(cmd, timeout=600, cwd=None):
    """proc.run_exe(cmd) as a CompletedProcess (returncode -1 on a timeout, its tree killed; 127 when missing)."""
    r = run_exe(cmd[0], cmd[1:], timeout=timeout, cwd=cwd)
    return subprocess.CompletedProcess(cmd, r.code, r.out, r.err)

def tool(name):
    return shutil.which(name)

def mmss(t):
    t = max(0, int(round(t)))
    return f'{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}' if t >= 3600 else f'{t // 60}:{t % 60:02d}'

def parse_time(s):
    """Parse seconds or m:ss / h:mm:ss timestamp string into float seconds."""
    s = str(s).strip()
    if re.fullmatch(r'\d+(\.\d+)?', s):
        return float(s)
    parts = s.split(':')
    if not all(re.fullmatch(r'\d+(\.\d+)?', p) for p in parts) or len(parts) > 3:
        raise ValueError(f'bad time "{s}" (seconds, m:ss or h:mm:ss)')
    v = 0.0
    for p in parts:
        v = v * 60 + float(p)
    return v

# ---- fetchers: link -> {kind: video|image|unreadable, file, sidecars, meta, reason}
def host_of(link):
    return (urllib.parse.urlparse(link).hostname or '').lower()

def host_in(host, pats):
    """Return True if lowercase hostname matches any exact or '*.domain' pattern in pats."""
    for p in pats or []:
        p = p.lower()
        if host == p or (p.startswith('*.') and (host.endswith(p[1:]) or host == p[2:])):
            return True
    return False

MEDIA_EXT = re.compile(r'(?i)\.(mp4|webm|mov|mkv|avi|m4v|m3u8|png|jpe?g|gif|webp|bmp)(\?|$)')

def matches(name, link):
    """Return True if fetcher name applies to normalized link."""
    c, web = CFG.get(name.replace('-public', ''), {}) or {}, bool(re.match(r'(?i)^https?://', link))
    h = host_of(link) if web else ''
    if name == 'file':
        return not web and osp.isfile(link)
    if name == 'manual':
        return True
    if not web:
        return False
    if name == 'jam-public':
        return host_in(h, c.get('hosts')) and '/c/' in urllib.parse.urlparse(link).path
    if name == 'image':
        return h in {k.lower() for k in (c.get('hosts') or {})}
    if name == 'jira':
        jb = host_of(os.environ.get('JIRA_BASE_URL', ''))
        return (host_in(h, c.get('hosts')) or (jb and h == jb)) and '/attachment' in urllib.parse.urlparse(link).path
    if name == 'http':
        return bool(MEDIA_EXT.search(urllib.parse.urlparse(link).path))
    return host_in(h, c.get('hosts'))

def select(link):
    """Select first configured fetcher matching link (falling back to 'manual')."""
    link = norm_link(link)
    order = [f for f in CFG.get('fetchers') or DEFAULTS['fetchers'] if f in FETCHERS]
    if 'manual' not in order:
        order.append('manual')
    for name in order:
        if matches(name, link):
            return name
    return 'manual'

def unreadable(reason):
    return {'kind': 'unreadable', 'reason': reason}

def http_get(url, dest=None, headers=None, timeout=60):
    """Fetch URL (a login stays with its host), writing to dest or returning (content_type, body_bytes)."""
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
    with net.open_url(req, timeout) as r:
        ctype = r.headers.get('Content-Type', '')
        if dest:
            with open(dest, 'wb') as f:
                shutil.copyfileobj(r, f)
                got, want = f.tell(), r.headers.get('Content-Length')
            if want and not r.headers.get('Content-Encoding') and got != int(want):   # a dropped connection reads as the end of the file
                raise OSError(f'{got} of {want} bytes came')
            return ctype, None
        return ctype, r.read()

def kind_of_file(p, ctype=''):
    if re.search(r'(?i)\.(gif|webp)$', p) and osp.isfile(p):   # a moving one is a recording
        try:
            from PIL import Image
            with Image.open(p) as im:
                if getattr(im, 'n_frames', 1) > 1:
                    return 'video'
        except (ImportError, OSError):
            pass
    if re.search(r'(?i)^image/', ctype) or re.search(r'(?i)\.(png|jpe?g|gif|webp|bmp)$', p):
        return 'image'
    return 'video'

def ytdlp(url, out_dir, extra=()):
    """Download video + English VTT subtitles using yt-dlp into out_dir, returning (file_path, error)."""
    exe = tool('yt-dlp')
    if not exe:
        return None, 'yt-dlp is not on PATH'
    r = run([exe, '-q', '--no-warnings', '--no-playlist', '-f', 'bv*+ba/b', '--merge-output-format', 'mp4', '--write-subs', '--write-auto-subs',   # param-ok: hang bound
             '--sub-format', 'vtt', '--sub-langs', 'en.*,en', '-o', osp.join(out_dir, 'video.%(ext)s'), *extra, url], timeout=1800)
    vids = [f for f in os.listdir(out_dir) if f.startswith('video.') and not f.endswith(('.vtt', '.part', '.ytdl'))]
    if r.returncode or not vids:
        return None, (r.stderr or r.stdout or 'no file').strip().splitlines()[-1][:300]
    return osp.join(out_dir, sorted(vids, key=lambda f: -osp.getsize(osp.join(out_dir, f)))[0]), None

def node_grab(*args):
    """Invoke lib/media_grab.py via Python/Playwright and return parsed JSON output dict."""
    py = osp.join(HERE, 'lib', 'media_grab.py')   # Python + Playwright (never node: a .py)
    if not osp.isfile(py):
        return {'error': 'lib/media_grab.py missing'}
    r = run([sys.executable, '-X', 'utf8', py, *args], timeout=120, cwd=HERE)   # param-ok: hang bound
    try:
        return json.loads((r.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'error': (r.stderr or 'no answer').strip()[:300]}

def f_file(link, d):
    side = next((x for x in (link + '.events.json', osp.splitext(link)[0] + '.events.json') if osp.isfile(x)), None)   # pokey / lane action log
    return {'kind': kind_of_file(link), 'file': link, 'sidecars': {'events': side} if side else {}}

def f_jam(link, d):
    """Fetch public jam.dev metadata, transcript sidecar, and video stream into d."""
    m = re.search(r'/c/([0-9a-f-]{8,})', link)
    if not m:
        return unreadable('not a jam.dev/c/<id> link')
    base = f'https://jam.dev/c/{m.group(1)}'
    side, meta = {}, {}
    try:
        _, md = http_get(base + '.md', timeout=30)   # param-ok: hang bound
        p = osp.join(d, 'jam.md')
        open(p, 'wb').write(md)
        side['jam'] = p
        fm = re.search(rb'^---\n(.*?)\n---', md, re.S)
        for line in (fm.group(1).decode('utf-8', 'replace').splitlines() if fm else []):
            k, _, v = line.partition(':')
            if k.strip() in ('type', 'browser', 'os', 'screen', 'date', 'capturedOn'):
                meta[k.strip()] = v.strip().strip('"')
    except urllib.error.HTTPError as e:
        return unreadable(f'jam not public (HTTP {e.code}): ask the tester to set "Anyone with the link" or attach the file')
    except (urllib.error.URLError, OSError) as e:
        return unreadable(f'jam.dev not reachable: {e}')
    try:
        _, tr = http_get(base + '/transcript.md', timeout=30)   # param-ok: hang bound
        p = osp.join(d, 'transcript.md')
        open(p, 'wb').write(tr)
        side['transcript'] = p
    except (urllib.error.URLError, OSError):
        pass
    if meta.get('type') and meta['type'] != 'video':
        return {**unreadable(f'jam type {meta["type"]}: no video (an Instant Replay is a DOM replay); ask the tester for a screen recording'), 'sidecars': side, 'meta': meta}
    g = node_grab(link, 'video', str(CFG['jam'].get('videoWaitMs', 30000)))
    media = [u for u in g.get('media') or [] if re.search(r'(?i)\.(m3u8|mpd|mp4|webm)', u)]
    attach = ('ask the tester or owner to attach the video file itself (downloaded from the jam: .mp4 or .webm) to the item, or a direct file '
              'link, then run evidence index on it')   # a private jam needs Jam access under the owner's login (not built)
    if not media:
        return {**unreadable(f'jam video stream not found ({g.get("error", "no media request")}): {attach}'), 'sidecars': side, 'meta': meta}
    f, err = ytdlp(media[0], d)
    if not f:
        return {**unreadable(f'jam video download failed ({clip(str(err), 200)}): {attach}'), 'sidecars': side, 'meta': meta}
    return {'kind': 'video', 'file': f, 'sidecars': side, 'meta': meta}

def f_sharepoint(link, d):
    """Download SharePoint video link using configured host cookies file."""
    h, cookies = host_of(link), CFG['sharepoint'].get('cookies') or {}
    c = cookies.get(h) or cookies.get('*') or ''
    if not c or not osp.isfile(c):
        return unreadable(f're-auth needed: no cookies file for {h} (media.sharepoint.cookies); ask the tester to share or attach the file')
    f, err = ytdlp(link, d, ['--cookies', c])
    if not f:
        auth = re.search(r'(?i)login|sign.?in|cookies|401|403', err or '')
        return unreadable(f're-auth needed: the cookies for {h} are expired' if auth else f'sharepoint download failed: {err}')
    return {'kind': 'video', 'file': f}

def f_gdrive(link, d):
    """Download Google Drive media file via `gws` CLI into d."""
    m = re.search(r'/d/([\w-]{10,})|[?&]id=([\w-]{10,})', link)
    gws = tool('gws')
    if not m:
        return unreadable('no Drive file id in the link')
    if not gws:
        return unreadable('gws is not configured (Drive / Meet recordings need it)')
    fid = m.group(1) or m.group(2)
    r = run([gws, 'drive', 'files', 'get', '--params', json.dumps({'fileId': fid, 'fields': 'name,mimeType', 'supportsAllDrives': True})], timeout=60)   # param-ok: hang bound
    try:
        info = json.loads(r.stdout)
    except ValueError:
        return unreadable(f'Drive file not readable with this account: {(r.stderr or r.stdout).strip()[:200]}')
    ext = osp.splitext(info.get('name', ''))[1] or ('.png' if 'image' in info.get('mimeType', '') else '.mp4')
    out = osp.join(d, f'drive{ext}')
    r = run([gws, 'drive', 'files', 'get', '--params', json.dumps({'fileId': fid, 'alt': 'media', 'supportsAllDrives': True}), '-o', out], timeout=1800)   # param-ok: hang bound
    if r.returncode or not osp.isfile(out):
        return unreadable(f'Drive download failed: {(r.stderr or r.stdout).strip()[:200]}')
    return {'kind': kind_of_file(out, info.get('mimeType', '')), 'file': out, 'meta': {'name': info.get('name', '')}}

def f_jira(link, d):
    """Download Jira attachment using JIRA_EMAIL/JIRA_API_TOKEN or JIRA_TOKEN credentials."""
    e, tok = os.environ, os.environ.get('JIRA_TOKEN')
    if e.get('JIRA_EMAIL') and e.get('JIRA_API_TOKEN'):
        auth = 'Basic ' + base64.b64encode(f"{e['JIRA_EMAIL']}:{e['JIRA_API_TOKEN']}".encode()).decode()
    elif tok:
        auth = f'Bearer {tok}'
    else:
        return unreadable('no Jira credentials (JIRA_EMAIL + JIRA_API_TOKEN or JIRA_TOKEN, as the tracker adapter)')
    name = urllib.parse.unquote(urllib.parse.urlparse(link).path.rstrip('/').split('/')[-1]) or 'attachment'
    out = osp.join(d, re.sub(r'[^\w.-]', '_', name) if '.' in name else 'attachment.bin')
    try:
        ctype, _ = http_get(link, out, {'Authorization': auth}, timeout=600)   # param-ok: hang bound
    except (urllib.error.URLError, OSError) as x:
        return unreadable(f'Jira attachment download failed: {x}')
    return {'kind': kind_of_file(out, ctype), 'file': out}

def f_image(link, d):
    """Extract and save primary image element from web page via media_grab."""
    sel = {k.lower(): v for k, v in (CFG['image'].get('hosts') or {}).items()}.get(host_of(link), 'img')
    out = osp.join(d, 'image.png')
    g = node_grab(link, 'image', sel, out)
    if g.get('image') and not osp.isfile(out):   # the page's fetch was refused (CORS): the image URL directly, as the page's visitor
        try:
            http_get(g['image'], out, {'Referer': link}, timeout=60)   # param-ok: hang bound
        except (urllib.error.URLError, OSError):
            pass
    if not osp.isfile(out) or osp.getsize(out) < 100:
        return unreadable(f'image not found on the page ({g.get("error", "no image")})')
    return {'kind': 'image', 'file': out, 'meta': {'src': g.get('image', '')}}

def f_ytdlp(link, d):
    f, err = ytdlp(link, d)
    return {'kind': 'video', 'file': f} if f else unreadable(f'yt-dlp could not read it: {err}')

def f_http(link, d):
    """Download direct HTTP media or HLS (.m3u8) stream into d, rejecting HTML pages."""
    if re.search(r'(?i)\.m3u8(\?|$)', link):
        return f_ytdlp(link, d)
    ext = (MEDIA_EXT.search(urllib.parse.urlparse(link).path) or [None, 'bin'])[1].lower()
    out = osp.join(d, f'download.{ext}')
    try:
        ctype, _ = http_get(link, out, timeout=600)   # param-ok: hang bound
    except (urllib.error.URLError, OSError) as e:
        return unreadable(f'download failed: {e}')
    if re.search(r'(?i)text/html', ctype):
        return unreadable('the link is a web page, not a media file')
    return {'kind': kind_of_file(out, ctype), 'file': out}

def f_manual(link, d):
    return unreadable('no fetcher reads this link')

FETCHERS = {'file': f_file, 'jam-public': f_jam, 'sharepoint': f_sharepoint, 'gdrive': f_gdrive, 'jira': f_jira, 'image': f_image,
            'ytdlp': f_ytdlp, 'http': f_http, 'manual': f_manual}

def seekable(path, src):
    """A recording without a duration (a browser's live WebM) cannot be seeked: one H.264 copy that can."""
    r = run([tool('ffprobe'), '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path], timeout=60)   # param-ok: hang bound
    if re.fullmatch(r'\s*\d+(\.\d+)?\s*', r.stdout or ''):
        return path
    out = osp.join(src, 'video-seekable.mp4')
    r = run([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-y', '-i', path, '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'aac', out], timeout=3600)   # param-ok: hang bound
    return out if not r.returncode and osp.isfile(out) else path

def fetch(link, refresh=False, key=''):
    """Fetch and cache normalized media link (converting unseekable video to H.264 MP4 when ffprobe present)."""
    link = norm_link(link)
    key, name = key or key_of(link), select(link)   # a verb passes the key it locked: a file still being written hashes anew
    d = key_dir(key)
    fj = osp.join(d, 'fetch.json')
    old = load_json(fj)
    src = osp.join(d, 'src')
    was = src + '.was'
    if osp.isdir(was):   # a refresh was killed: its src is partial, the kept copy is the good one
        shutil.rmtree(src, ignore_errors=True)
        try:
            os.replace(was, src)
        except OSError:   # Windows: a run still has the partial file open
            return dict(unreadable('another run still reads a file of a failed refresh: run this again when it ends'), key=key, link=link, fetcher=name, sidecars={}, meta={})
    if old and not refresh and old.get('kind') in ('video', 'image') and osp.isfile(old.get('file', '')) and (name != 'file' or (old.get('srcSha') == sha_file(link) and old.get('sha') == sha_file(old['file']))):
        if name == 'file' and (side := f_file(link, '')['sidecars']) != old.get('sidecars'):   # an equal copy: its own action log, not the first one's
            old['sidecars'] = side
            save_json(fj, old)
        old['cached'] = True
        return old
    shutil.rmtree(was if osp.isdir(src) else src, ignore_errors=True)
    if osp.isdir(src):   # kept until the new copy is here: a refresh of a dead link leaves the old one usable
        try:
            os.replace(src, was)
        except OSError:   # Windows: another run reads a file in it: replaced in place, a copy kept (whole or absent)
            shutil.rmtree(was + '.tmp', ignore_errors=True)
            try:
                shutil.copytree(src, was + '.tmp')
                os.replace(was + '.tmp', was)
            except OSError as e:   # disk full, a locked file: the old copy stays as it is
                shutil.rmtree(was + '.tmp', ignore_errors=True)
                return dict(unreadable(f'the refresh could not keep a copy of the old file: {e}'), key=key, link=link, fetcher=name, sidecars={}, meta={})
            shutil.rmtree(src, ignore_errors=True)
    os.makedirs(src, exist_ok=True)
    t0 = time.time()
    try:
        res = FETCHERS[name](link, src)
    except Exception as e:   # one broken fetcher never hides the link: it is unreadable, with the reason
        res = unreadable(f'{name} failed: {type(e).__name__}: {e}')
    res.update({'key': key, 'link': link, 'fetcher': name, 'fetchSec': round(time.time() - t0, 1), 'pipeline': PIPE})
    res.setdefault('sidecars', {})
    res.setdefault('meta', {})
    if res['kind'] == 'unreadable' and osp.isdir(was):
        shutil.rmtree(src, ignore_errors=True)
        with contextlib.suppress(OSError):   # the partial file is held open: the next fetch puts the kept copy back
            os.replace(was, src)
    if res['kind'] == 'video' and tool('ffprobe'):
        res['srcSha'] = sha_file(res['file'])
        res['file'] = seekable(res['file'], src)
    if res['kind'] in ('video', 'image'):
        res['sha'] = sha_file(res['file'])
        res.setdefault('srcSha', res['sha'])
        res['bytes'] = osp.getsize(res['file'])
        shutil.rmtree(was, ignore_errors=True)   # only now: a kill in the conversion or the hash leaves the kept copy
        save_json(fj, res)
    elif res['kind'] != 'unreadable':
        shutil.rmtree(was, ignore_errors=True)
    return res

# ---- probe: ffprobe facts
def probe(path):
    """Inspect video duration, dimensions, and non-silent audio presence with ffprobe/ffmpeg."""
    exe = tool('ffprobe')
    if not exe:
        raise RuntimeError('ffprobe is not on PATH')
    r = run([exe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation', '-of', 'json', path], timeout=60)   # param-ok: hang bound
    j = json.loads(r.stdout or '{}') if not r.returncode else {}
    if not any(s.get('codec_type') in ('video', 'audio') for s in j.get('streams', [])):   # nothing is saved: the next look asks again
        raise RuntimeError(f"ffprobe found no picture and no sound (exit {r.returncode}): {(r.stderr or '').strip()[-200:]}")
    v = next((s for s in j.get('streams', []) if s.get('codec_type') == 'video'), {})
    info = {'duration': float(j.get('format', {}).get('duration') or 0), 'width': int(v.get('width') or 0), 'height': int(v.get('height') or 0),
            'audio': any(s.get('codec_type') == 'audio' for s in j.get('streams', []))}
    turn = next((x['rotation'] for x in v.get('side_data_list') or [] if x.get('rotation')), (v.get('tags') or {}).get('rotate') or 0)
    if int(float(turn)) % 180:   # a phone held upright: every decoder turns the frames, the header keeps the sensor's size
        info['width'], info['height'] = info['height'], info['width']
    if info['audio']:   # a recorder without a mic writes a silent track: no STT call for it
        r = run([tool('ffmpeg') or 'ffmpeg', '-hide_banner', '-i', path, '-vn', '-af', 'volumedetect', '-f', 'null', '-'], timeout=600)   # param-ok: hang bound
        m = re.search(r'max_volume: (-?[\d.]+) dB', r.stderr or '')
        info['maxDb'] = float(m.group(1)) if m else None
        if m and float(m.group(1)) < float(CFG['stt']['mutedDb']):
            info['audio'] = False
            info['silent'] = True
    return info

# ---- parts: detect (video_detect.py), bench (video_bench.py) and doc (video_doc.py) run in this module's namespace
def _part(name):
    """Run video_<name>.py (sections moved out of this file) here: same globals (need_cv's cv2 / np too), cached bytecode."""
    path = osp.join(HERE, f'video_{name}.py')
    exec(importlib.machinery.SourceFileLoader(f'video_{name}', path).get_code(f'video_{name}'), globals())

_part('detect')

# ---- transcribe: sidecars first (Jam transcript, VTT), else the local OpenAI-compatible STT server on speech pieces
def parse_vtt(p):
    """Parse WebVTT caption file p into deduplicated [{t, t_end, text, source}] segments."""
    segs, cur = [], None
    lines = list(open(p, encoding='utf-8', errors='replace'))
    for line, after in zip(lines, lines[1:] + ['']):
        m = re.match(r'\s*((?:\d+:)?\d+:\d+[.,]\d+)\s*-->\s*((?:\d+:)?\d+:\d+[.,]\d+)', line)
        if m:
            cur = {'t': parse_time(m.group(1).replace(',', '.')), 't_end': parse_time(m.group(2).replace(',', '.')), 'text': '', 'source': 'vtt'}
            segs.append(cur)
        elif cur is not None and line.strip() and not (line.strip().isdigit() and '-->' in after):   # a cue's number
            txt = re.sub(r'<[^>]+>', '', line.strip())
            if txt and not cur['text'].endswith(txt):
                cur['text'] = (cur['text'] + ' ' + txt).strip()
    out, before = [], []
    for s in segs:   # rolling auto-subs repeat the end of the line before: keep only new words
        words = s['text'].split()
        n = next((n for n in range(min(len(before), len(words)), 2, -1) if before[-n:] == words[:n]), len(words) if words == before else 0)
        before = words or before
        if words[n:]:
            out.append({**s, 'text': ' '.join(words[n:])})
    return out

def parse_jam_transcript(p):
    """Parse timestamped Jam transcript markdown file p into speech segments."""
    segs = []
    for line in open(p, encoding='utf-8', errors='replace'):
        m = re.match(r'\s*[-*]?\s*\[(\d+:\d+(?::\d+)?)\]\s*(.+)', line)
        if m:
            segs.append({'t': parse_time(m.group(1)), 'text': m.group(2).strip(), 'source': 'jam'})
    for a, b in zip(segs, segs[1:]):
        a['t_end'] = b['t']
    if segs:
        segs[-1]['t_end'] = segs[-1]['t'] + 10
    return segs

def endpoint_up(base, timeout=5):
    """Return True if local OpenAI-compatible STT HTTP server at base responds."""
    try:
        net.open_url(urllib.request.Request(base.rstrip('/') + '/v1/models', headers={'User-Agent': 'kit-media-evidence'}), timeout).read(200)
        return True
    except urllib.error.HTTPError:   # it answered (no /v1/models route): up
        return True
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return False

def speech_pieces(wav, dur):
    """Detect non-silent intervals in wav via ffmpeg silencedetect and cap piece lengths at CFG.stt.pieceSec."""
    r = run([tool('ffmpeg') or 'ffmpeg', '-hide_banner', '-i', wav, '-af', f"silencedetect=noise={CFG['stt']['silenceDb']}dB:d=0.6", '-f', 'null', '-'], timeout=600)   # param-ok: hang bound
    sil, start = [], None
    for m in re.finditer(r'silence_(start|end): (-?[\d.]+)', r.stderr or ''):
        if m.group(1) == 'start':
            start = float(m.group(2))
        else:
            sil.append((max(0.0, start or 0.0), float(m.group(2))))
            start = None
    if start is not None:
        sil.append((start, dur))
    speech, t = [], 0.0
    for a, b in sil:
        if a - t >= 0.4:
            speech.append((t, a))
        t = b
    if dur - t >= 0.4:
        speech.append((t, dur))
    piece, out = max(5.0, float(CFG['stt']['pieceSec'])), []
    for a, b in speech:
        while b - a > piece:
            out.append((a, a + piece))
            a += piece
        out.append((a, b))
    return out

def multipart(fields, file_field, file_path):
    """Encode multipart/form-data body and Content-Type header for WAV audio upload."""
    bnd = 'kit' + hashlib.md5(file_path.encode()).hexdigest()
    body = b''
    for k, v in fields.items():
        body += f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    body += f'--{bnd}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{osp.basename(file_path)}"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
    body += open(file_path, 'rb').read() + f'\r\n--{bnd}--\r\n'.encode()
    return body, f'multipart/form-data; boundary={bnd}'

def transcribe(path, info, fj, out_dir):
    """Transcribe video audio using Jam transcript, VTT subtitles, or local STT endpoint."""
    side = fj.get('sidecars') or {}
    if side.get('transcript'):
        segs = parse_jam_transcript(side['transcript'])
        if segs:
            return {'source': 'jam', 'segments': segs}
    src = osp.join(key_dir(fj['key']), 'src')   # never the tester's own folder (a file link)
    vtts = [osp.join(src, f) for f in os.listdir(src) if f.endswith('.vtt')] if osp.isdir(src) else []
    if vtts and (segs := parse_vtt(vtts[0])):   # an unreadable file: the speech server below
        return {'source': 'vtt', 'segments': segs}
    if not info.get('audio'):
        return {'source': 'none', 'reason': 'silent audio track (no mic)' if info.get('silent') else 'no audio track', 'segments': []}
    c = CFG['stt']
    if not c.get('baseUrl'):
        return {'source': 'none', 'reason': 'no local STT configured (media.stt.baseUrl)', 'segments': [], 'degraded': True}
    if not endpoint_up(c['baseUrl']):
        return {'source': 'none', 'reason': 'waiting for local STT: it does not answer', 'segments': [], 'degraded': True}
    wav = osp.join(out_dir, 'audio.wav')
    r = run([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-y', '-i', path, '-vn', '-ac', '1', '-ar', '16000', wav], timeout=900)   # param-ok: hang bound
    if r.returncode:
        return {'source': 'none', 'reason': f'audio extract failed: {r.stderr.strip()[:200]}', 'segments': [], 'degraded': True}
    segs, t0 = [], time.time()
    for n, (a, b) in enumerate(speech_pieces(wav, info['duration'])):
        piece = osp.join(out_dir, f'piece-{n:03d}.wav')
        cut = run([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-y', '-ss', f'{a:.2f}', '-to', f'{b:.2f}', '-i', wav, piece], timeout=120)   # param-ok: hang bound
        if cut.returncode or not osp.isfile(piece):
            return {'source': 'stt', 'reason': f'audio cut failed at {mmss(a)}', 'segments': segs, 'degraded': True}
        try:
            body, ctype = multipart({'model': c['model']}, 'file', piece)
            req = urllib.request.Request(c['baseUrl'].rstrip('/') + c['path'], body, {'Content-Type': ctype, 'User-Agent': 'kit-media-evidence'})
            txt = json.loads(net.open_url(req, int(c['timeoutSec'])).read()).get('text', '').strip()
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
            return {'source': 'stt', 'reason': f'local STT failed at {mmss(a)}: {e}', 'segments': segs, 'degraded': True, 'sec': round(time.time() - t0, 1)}
        finally:
            try:
                os.remove(piece)
            except OSError:
                pass
        if txt:
            segs.append({'t': round(a, 2), 't_end': round(b, 2), 'text': txt, 'source': 'stt'})
    try:
        os.remove(wav)
    except OSError:
        pass
    return {'source': 'stt', 'segments': segs, 'sec': round(time.time() - t0, 1)}

# ---- vision: the keyframes vidy reads (Read tool, batches) and writes back as screen text + a UI line each; no model call here
VIDY_EDGE = int(CFG['vidy']['edge'])   # the frame vidy reads: native resolution, long edge <= media.vidy.edge px

def segments_of(dur):
    n = max(1, -(-int(dur) // max(1, int(CFG['vidy']['segmentSec'])))) if dur else 1
    step = dur / n if dur else 0
    return [(round(i * step, 2), round((i + 1) * step, 2)) for i in range(n)]

def vision_targets(det, fj):
    """The detector's keyframes as they are (full frames, native size up to 2000 px, the budget already applied), each in its
    segment; vidy reads only these."""
    if fj.get('kind') == 'image':
        return [{'ref': 'image', 't': 0, 'file': fj['file'], 'segment': 1}]
    segs, out, by = segments_of(float(det.get('duration') or 0)), [], {}
    for k in det.get('keyframes') or []:   # one target per image: a crops montage holds several deltas on one base
        for f in k.get('images') or ([k['file']] if k.get('file') else []):
            if f in by:
                by[f]['refs'].append(k['ref'])
            elif osp.isfile(f):
                by[f] = dict({'ref': k['ref'], 't': k['t'], 'file': f, 'kind': k.get('kind'), 'refs': [k['ref']],
                              'segment': next((i for i, (s, e) in enumerate(segs, 1) if s <= k['t'] < e), len(segs))}, **({'base': k['base']} if k.get('base') else {}))
                out.append(by[f])
    return out

def vision(det, fj, out_dir):
    tg = vision_targets(det, fj)
    return {'items': [], 'pending': tg, 'segments': len(segments_of(float(det.get('duration') or 0))), 'maxFrames': len(tg), 'budget': det.get('budget'),
            'reason': f'{len(tg)} keyframes unread: run vidy' if tg else 'no keyframes'}

def imread(p):
    """cv2.imread for any file name (OpenCV on Windows opens no non-ASCII path) -> the image, None when unreadable."""
    import cv2
    import numpy as np
    try:
        return cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None

def image_tokens(p):
    """Claude's image input cost of one file (claude_tokens)."""
    img = imread(p)
    return claude_tokens(img.shape[1], img.shape[0]) if img is not None else 0

def frames(key, segment=None):
    """Format pending keyframe batches for visual reading under key (optionally filtered to one segment)."""
    ix = ix_dir(key)
    vi = load_json(osp.join(ix, 'vision.json') if ix else '')
    if vi is None:
        raise FileNotFoundError(f'no index for {key}: run pokey.py evidence index <link> first')
    pend, c = vi.get('pending') or [], CFG['vidy']
    nseg, bat = int(vi.get('segments') or 1), max(1, int(c['batch']))
    lines = [f"# {key}: {len(pend)} keyframes unread, {len(vi.get('items', []))} read · {nseg} segment(s) · the detector's {vi.get('maxFrames', len(pend))} keyframes"
             f" (read only these) · read {bat} per turn (parallel Read calls, time order)",
             'crops image (kNNN+kMMM ... on kBBB): changes only; the screen at kNNN = frame kBBB with each tile `kNNN m:ss @x,y` pasted at x,y (px)']
    same = [f"{k['ref']} = {k['base']}" for k in (load_json(osp.join(ix, 'detect.json')) or {}).get('keyframes') or [] if k.get('base') and not k.get('boxes')]
    if same:
        lines.append(f"no image (same screen as its base): {', '.join(same)}")
    if nseg > 1 and segment is None:
        lines.append(f'segments: one vidy per segment (pokey.py evidence frames {key} -Segment <n>), then one merge of the timeline and answer')
    for sg in ([int(segment)] if segment else range(1, nseg + 1)):
        mine = [x for x in pend if int(x.get('segment') or 1) == sg]
        if nseg > 1:
            lines.append(f'## segment {sg}/{nseg}: {len(mine)} unread')
        for n in range(0, len(mine), bat):
            lines.append(f'batch {n // bat + 1}:')
            lines += [f"{'+'.join(x.get('refs') or [x['ref']])} {mmss(x['t'])}{' crops on ' + x['base'] if x.get('base') else ''}: {x['file']}" for x in mine[n:n + bat]]
    lines.append(f"items: {osp.join(ix, 'vision-items' + (f'-s{segment}' if segment else '') + '.json')} -> pokey.py evidence write-vision {key} -File <items>")
    return lines

def write_vision(key, items_file, model=None, tokens=None):
    """Merge read vision items from items_file into vision.json and rebuild index.md for key."""
    ix = ix_dir(key)
    old = load_json(osp.join(ix, 'vision.json') if ix else '')
    if old is None:
        raise FileNotFoundError(f'no index for {key}: run pokey.py evidence index <link> first')
    rows = load_json(items_file)
    rows = rows.get('items') if isinstance(rows, dict) else rows
    if not isinstance(rows, list) or not rows:
        raise ValueError(f'{items_file}: a JSON list of {{ref, t, text, ui, frames}} is required')
    items, read = [], []
    for n, r in enumerate(rows, 1):
        fr = [str(p) for p in (r.get('frames') or [])] if isinstance(r, dict) else []
        if not fr or not (str(r.get('text') or '').strip() or str(r.get('ui') or '').strip()):
            raise ValueError(f'{items_file} item {n}: text or ui, and the frames read, are required')
        gone = [p for p in fr if not osp.isfile(p)]
        if gone:
            raise ValueError(f'{items_file} item {n}: frame not found: {gone[0]}')
        read += [p for p in fr if p not in read]
        items.append({'ref': str(r.get('ref') or f'f{n:02d}'), 't': round(parse_time(r.get('t', 0)), 2), 'text': str(r.get('text') or '').strip(),
                      'ui': clip(str(r.get('ui') or ''), 300), 'frames': fr})
    same = lambda p: osp.normcase(osp.abspath(p))
    img, kfs = sum(image_tokens(p) for p in read), {same(f) for x in (load_json(osp.join(ix, 'detect.json')) or {}).get('keyframes') or [] for f in x.get('images') or [x.get('file')] if f}
    extra = [p for p in read if kfs and same(p) not in kfs]   # vidy reads the detector's keyframes only
    lk = os_lock(osp.join(ix, 'vision.json.lock'), 120)   # segment vidys write one after another: merge, never overwrite
    if not lk:
        raise RuntimeError('vision.json is locked by another write-vision for 120 s')
    try:
        old = load_json(osp.join(ix, 'vision.json')) or old
        keep = [x for x in old.get('items') or [] if (x['ref'], x['t']) not in {(y['ref'], y['t']) for y in items}]
        seen = {same(p) for x in old.get('items') or [] for p in x.get('frames') or []}
        new = [p for p in read if same(p) not in seen]   # a frame read again is counted once
        done = seen | {same(p) for p in read}
        left = [x for x in old.get('pending') or [] if same(x['file']) not in done]
        res = dict(old, by='vidy', reason=f'{len(left)} keyframes unread: run vidy' if left else '', model=model or CFG['vidy']['model'], items=sorted(keep + items, key=lambda x: x['t']),
                   framesRead=len(done), imageTokens=int(old.get('imageTokens') or 0) + sum(image_tokens(p) for p in new),
                   tokens=(int(old.get('tokens') or 0) + int(tokens)) if tokens else old.get('tokens'),
                   pending=left)
        save_json(osp.join(ix, 'vision.json'), res)
    finally:
        lk.close()
    b = build(key)
    return {'key': key, 'items': len(items), 'framesRead': len(read), 'maxFrames': int(res.get('maxFrames') or 0), 'extra': len(extra), 'imageTokens': img,
            'tokens': int(tokens) if tokens else None, 'model': res['model'], 'unread': len(res['pending']), 'index': b['index']}

# ---- index: chunks of 20-60 s split at page changes / idle, one row each; two levels for long videos
def chunks_of(dur, cuts):
    """Partition video duration [0, dur] into bounded time chunks aligned near activity cuts."""
    c = CFG['chunk']
    lo, hi = max(1.0, float(c['minSec'])), max(2.0, float(c['maxSec']), float(c['minSec']))
    cuts = sorted({round(x, 2) for x in cuts if 0 < x < dur})
    out, s = [], 0.0
    while s < dur - 0.01:
        cand = [x for x in cuts if lo <= x - s <= hi]
        e = cand[0] if cand else min(dur, s + hi)
        if dur - e < lo / 2:
            e = dur
        out.append((round(s, 2), round(e, 2)))
        s = e
    return out or [(0.0, round(dur, 2))]

def pt(p):
    return f'({p[0]:.2f},{p[1]:.2f})' if p else ''

def ev_line(r):
    """Render one normalized timeline event dict r as a compact index.md line."""
    b = r.get('box')
    where = f' at {pt(b[:2])} {b[2] - b[0]:.2f}x{b[3] - b[1]:.2f}' if b else ''
    if r['kind'] == 'cursor':
        return f"{mmss(r['t'])} cursor {pt(r['from'])}->{pt(r['to'])}"
    if r['kind'] == 'idle':
        return f"{mmss(r['t'])}-{mmss(r['t_end'])} idle"
    click = f"click? {pt(r['cursor'])} -> " if r.get('click') == 'guess' else ('click ' if r.get('click') and r['kind'] not in ('click', 'tap') else '')
    what = f"{r['kind']} {mmss(r['t'])}-{mmss(r['t_end'])} ({r['dur']:g} s)" if r.get('dur') is not None else r['kind']
    said = ''.join(f' "{r[k]}"' for k in ('target', 'text') if r.get(k))
    src = '' if r.get('source', 'detect') == 'detect' else f" [{r['source']}]"
    fr = r.get('frames') or {}
    refs = (f" {fr.get('before') or '-'}->{fr['after']}" if fr.get('after') else '') + (' (same)' if fr.get('same') else '') +         (f" peak {fr['peak']}" if fr.get('peak') else '') + (f" during {','.join(fr['during'])}" if fr.get('during') else '')
    return f"{mmss(r['t'])} {click}{what}{said}{where}{' error' if r.get('error') else ''}{src}{refs}"

def clip(s, n):
    s = re.sub(r'\s+', ' ', s or '').strip()
    return s if len(s) <= n else s[:n - 1] + '…'

def build(key):
    """Assemble time-chunked index.json and index.md for key from detect, transcribe, and vision outputs."""
    kd, ix = key_dir(key), ix_dir(key)
    fj = load_json(osp.join(kd, 'fetch.json')) or {}
    det = load_json(osp.join(ix, 'detect.json')) or {'events': [], 'duration': 0}
    tr = load_json(osp.join(ix, 'transcribe.json')) or {'segments': [], 'source': 'none', 'reason': 'not run'}
    vi = load_json(osp.join(ix, 'vision.json')) or {'items': [], 'reason': 'not run'}
    info = load_json(osp.join(ix, 'probe.json')) or {}
    dur = float(info.get('duration') or det.get('duration') or 0)
    rows = [r for r in det.get('events', []) if r['kind'] != 'cursor']
    if fj.get('kind') == 'image':
        spans = [(0.0, 0.0)]
    else:
        cuts = [r['t'] for r in rows if r['kind'] in ('page-change', 'modal')] + [(r['t'] + r['t_end']) / 2 for r in rows if r['kind'] == 'idle']
        spans = chunks_of(dur, cuts)
    vis = {f"{x['ref']}@{x['t']}": x for x in vi.get('items', [])}
    pend = vi.get('pending') or []
    def rel(p):
        try:
            return osp.relpath(p, ix)
        except ValueError:   # another drive
            return p
    out = []
    for n, (s, e) in enumerate(spans, 1):
        inside = lambda x: (s <= x['t'] < e) or (s == e == 0) or (n == len(spans) and x['t'] >= s)
        evs = [r for r in rows if inside(r)]
        curs = [r for r in det.get('events', []) if r['kind'] == 'cursor' and inside(r)]
        say = ' '.join(x['text'] for x in tr.get('segments', []) if inside(x))
        screen = [vis[x]['text'] for x in vis if inside(vis[x])]
        ui = [vis[x]['ui'] for x in vis if inside(vis[x]) and vis[x].get('ui')]
        unread = [f"{x['ref']} {mmss(x['t'])}{' crops on ' + x['base'] if x.get('base') else ''} {rel(x['file'])}" for x in pend if inside(x)]
        flags = sorted({m.group(1).lower() for m in ERR_RE.finditer(say + ' ' + ' '.join(screen))})
        out.append({'id': f'c{n:02d}', 'start': s, 'end': e, 'say': clip(say, 400), 'screen': clip(' | '.join(screen), 300), 'ui': clip(' | '.join(ui), 200), 'unread': unread,
                    'events': [ev_line(r) for r in evs if r['kind'] != 'idle'][:12], 'more': max(0, len([r for r in evs if r['kind'] != 'idle']) - 12),
                    'cursorMoves': len(curs), 'flags': flags, 'error': bool(flags)})
    meta = fj.get('meta') or {}
    mtxt = ' · '.join(f'{k} {meta[k]}' for k in ('type', 'browser', 'os', 'screen', 'date', 'capturedOn', 'name') if meta.get(k))
    head = [f"# media {key} · {fj.get('fetcher', '?')} · {fj.get('kind', '?')}" + (f" · {mmss(dur)}" if dur else '') + (f" · {info.get('width')}x{info.get('height')}" if info.get('width') else ''),
            f"link: {fj.get('link', '')}" + (f' · {mtxt}' if mtxt else ''),
            f"events: {'PICTURES ' + det['reason'] + ' · ' if det.get('reason') else ''}{', '.join(f'{k} {v}' for k, v in (det.get('counts') or {}).items()) or 'none'}{' · ignored: ' + str(len(det['tickers'])) + ' ticking cells (a clock)' if det.get('tickers') else ''} (click? = guessed from the pointer; boxes and points are fractions of the frame)",
            f"speech: {tr.get('source')}{' (' + tr['reason'] + ')' if tr.get('reason') else ''} · screen text: {len(vi.get('items', []))} frames" +
            (f" (vidy {vi.get('model')})" if vi.get('by') == 'vidy' else '') + (f" · {len(pend)} keyframes unread: run vidy (pokey.py evidence frames {key}; paths under {ix})" if pend else
            (f" ({vi['reason']})" if vi.get('reason') and not vi.get('items') else '')),
            f"read: pokey.py evidence read-chunk {key} <start> <end> | -At <m:ss> -Window <s> | -AroundError", '']
    pub = load_json(osp.join(ix, 'doc', 'published.json')) or {}
    if pub.get('doc'):   # vidy's analysis doc: its findings first, one named frame when looks matter
        head.insert(-2, f"analysis doc: {pub['doc']} ({pub.get('at', '')}): use its findings; when the look of the screen matters, open the frame a finding names (read-chunk {key} -At <m:ss>)")
    def row(c):
        r = [f"## {c['id']} {mmss(c['start'])}-{mmss(c['end'])}{' [error: ' + ', '.join(c['flags']) + ']' if c['flags'] else ''}"]
        if c['say']:
            r.append(f"say: {c['say']}")
        if c['screen']:
            r.append(f"screen: {c['screen']}")
        if c['ui']:
            r.append(f"ui: {c['ui']}")
        if c['unread']:
            r.append(f"keyframes (unread: run vidy): {' · '.join(c['unread'])}")
        r += [f'- {x}' for x in c['events']]
        if c['more']:
            r.append(f"- +{c['more']} more events (read-chunk lists them)")
        if c['cursorMoves']:
            r.append(f"cursor: {c['cursorMoves']} moves")
        return '\n'.join(r)
    files = {}
    if dur > float(CFG['chunk']['twoLevelOverSec']):
        sec = float(CFG['chunk']['sectionSec'])
        lines = list(head)
        for n in range(int(dur // sec) + 1):
            part = [c for c in out if n * sec <= c['start'] < (n + 1) * sec]
            if not part:
                continue
            name = f'index-s{n:02d}.md'
            files[name] = '\n\n'.join(row(c) for c in part) + '\n'
            fl = sorted({f for c in part for f in c['flags']})
            pages = sum(1 for c in part for x in c['events'] if 'page-change' in x)
            lines.append(f"## s{n:02d} {mmss(n * sec)}-{mmss(min(dur, (n + 1) * sec))} · {len(part)} chunks · {pages} page changes{' · error: ' + ', '.join(fl) if fl else ''} -> {name}")
            say = clip(' '.join(c['say'] for c in part), 160)
            if say:
                lines.append(f'say: {say}')
        files['index.md'] = '\n'.join(lines) + '\n'
    else:
        files['index.md'] = '\n'.join(head) + '\n'.join(row(c) for c in out).replace('\n## ', '\n\n## ') + '\n'
    for name, txt in files.items():
        with open(osp.join(ix, name), 'w', encoding='utf-8') as f:
            f.write(txt)
    tok = len(files['index.md'].encode('utf-8')) // 4
    save_json(osp.join(ix, 'index.json'), {'key': key, 'duration': dur, 'kind': fj.get('kind'), 'chunks': out, 'tokens': tok, 'files': sorted(files)})
    return {'index': osp.join(ix, 'index.md'), 'tokens': tok, 'chunks': len(out), 'files': sorted(files)}

# ---- read: one window's text + frames as JPEGs
def window(start, end, at, win, dur):
    """Resolve and clamp [start, end] seconds window (centered around at when supplied)."""
    if at is not None:
        w = float(win if win is not None else 20)
        s, e = parse_time(at) - w / 2, parse_time(at) + w / 2
    else:
        s, e = parse_time(start if start is not None else 0), parse_time(end) if end is not None else dur
    if dur:
        s, e = max(0.0, min(s, dur)), max(0.0, min(e, dur))
    else:
        s = max(0.0, s)
    if e < s or (e == s and dur):
        raise ValueError(f'empty window {mmss(s)}-{mmss(e)} (video {mmss(dur)})')
    return round(s, 2), round(e, 2)

def error_windows(ixj, det, win):
    """Return merged [start, end] windows padded by win seconds around error-flagged index chunks."""
    w, pts = float(win or 20), []
    for c in ixj.get('chunks', []):
        if c.get('error'):
            pts.append((c['start'], c['end']))
    out = []
    for s, e in sorted(pts):
        s, e = max(0.0, s - w / 2), min(ixj.get('duration') or e + w, e + w / 2)
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return [(round(a, 2), round(b, 2)) for a, b in out]

def read(key, start=None, end=None, at=None, win=None, around_error=False, frames=3, size=1280, out=None):
    """Return formatted timeline lines and exported JPEG frame paths for one window of key."""
    kd, ix = key_dir(key), ix_dir(key)
    fj, ixj = load_json(osp.join(kd, 'fetch.json')), load_json(osp.join(ix, 'index.json') if ix else '')
    if not fj or not ixj:
        raise FileNotFoundError(f'no index for {key}: run pokey.py evidence index <link> first')
    det = load_json(osp.join(ix, 'detect.json')) or {'events': []}
    tr = load_json(osp.join(ix, 'transcribe.json')) or {'segments': []}
    vi = load_json(osp.join(ix, 'vision.json')) or {'items': []}
    dur = float(ixj.get('duration') or 0)
    out = out or osp.join(kd, 'reads')
    os.makedirs(out, exist_ok=True)
    if fj['kind'] == 'image':
        img = imread(fj['file'])
        if img is None:
            return [f"{key}: image unreadable: {fj['file']}"]
        p = save_jpeg(img, osp.join(out, f'{key}-image.jpg'), size)
        return [f'image {key}: {p}'] + [f"screen: {x['text']}" for x in vi.get('items', [])] + [f"unread image: {x['file']} (run vidy)" for x in vi.get('pending') or []]
    wins = error_windows(ixj, det, win) if around_error else [window(start, end, at, win, dur)]
    if around_error and not wins:
        return [f'{key}: no chunk has an error flag (index.md); read a window by time instead']
    lines = []
    for s, e in wins:
        lines.append(f'# {key} {mmss(s)}-{mmss(e)}')
        lines += [f"chunk {c['id']} {mmss(c['start'])}-{mmss(c['end'])}{' [error]' if c.get('error') else ''}" for c in ixj['chunks'] if c['start'] < e and c['end'] > s or c['start'] == s]
        lines += [f"say {mmss(x['t'])}: {x['text']}" for x in tr.get('segments', []) if x['t'] <= e and (x['t'] >= s or (x.get('t_end') or x['t']) > s)]   # also what began before it and goes on
        lines += [f'- {ev_line(r)}' for r in det.get('events', []) if r['t'] <= e and (r['t'] >= s or (r.get('t_end') or r['t']) > s)]
        seen = max((x for x in vi.get('items', []) if x['t'] < s), key=lambda x: x['t'], default=None)
        lines += [f"screen {mmss(seen['t'])} (the last one read before this part): {clip(seen['text'], 500)}"] if seen else []
        lines += [f"screen {mmss(x['t'])}: {clip(x['text'], 500)}" for x in vi.get('items', []) if s <= x['t'] <= e]
        lines += [f"unread {x['ref']} {mmss(x['t'])}: {x['file']} (run vidy)" for x in vi.get('pending') or [] if s <= x['t'] <= e]
        ts = [s] + [k['t'] for k in det.get('keyframes') or [] if s < k['t'] < e] + [max(s, e - 0.1)]   # the detector's keyframes in the window
        pick = []
        for t in ts:
            if not pick or t - pick[-1] >= 1.0:
                pick.append(t)
        n = max(1, int(frames))
        if len(pick) > n:
            pick = [pick[round(i * (len(pick) - 1) / (n - 1))] for i in range(n)] if n > 1 else [pick[-1]]
        elif len(pick) < n and n > 1:   # dense reading (vidy's verify phase): evenly spaced frames fill the rest
            pick = sorted(set(pick) | {round(s + i * (e - s) / (n - 1), 2) for i in range(n)})[:max(n, len(pick))]
            pick = [pick[round(i * (len(pick) - 1) / (n - 1))] for i in range(n)]
        import cv2
        cap = cv2.VideoCapture(fj['file'])
        for t in pick:
            fr = grab(fj['file'], t, cap)
            if fr is not None:
                lines.append(f"frame {mmss(t)}: {save_jpeg(fr, osp.join(out, f'{key}-{int(t * 10):06d}.jpg'), int(size))}")
        cap.release()
    return lines

_part('bench')   # the bench section: video_bench.py
_part('doc')   # vidy's analysis doc: video_doc.py

# ---- verbs: fetch, index, status under one lock per video and the local-stt lease (OS locks: a dead holder frees them)
def os_lock(path, wait_sec, say=''):
    """locks.locked(path) held until .close() (an ExitStack), or None when not taken within wait_sec; prints say first when it waits."""
    if say and locks.lock_held(path):
        print(say, flush=True)
    st = contextlib.ExitStack()
    try:
        st.enter_context(locks.locked(path, stale=max(wait_sec - 10, 1)))   # locked waits stale + 10 s
    except TimeoutError:
        return None
    return st

def kitbag_mod():
    sys.path.insert(0, osp.join(KIT, 'kitlib', 'bossy'))
    import kitbag
    return kitbag

def log(event, fields):
    """Write a media-evidence call telemetry event without raising on missing kitbag context."""
    try:
        kitbag_mod().kitlog('calls', event, fields)
    except Exception:
        pass

def stt_stage(key, wait_min, agent):
    """transcribe on the local STT server: pokey.py evidence stt holds the local-stt lease (lib/video.py) and the memory gate."""
    if not needs(key, 'transcribe'):
        return stage(key, 'transcribe')
    r = run([sys.executable, '-X', 'utf8', osp.join(KIT, 'kitlib', 'pokey', 'pokey.py'), 'evidence', 'stt', key, '-WaitMinutes', f'{wait_min:g}',
             '-Agent', agent] + (['-Refresh'] if '--refresh' in sys.argv else []), timeout=int(wait_min * 60) + 3600)
    for line in (r.stdout or '').splitlines():
        if line.startswith(('waiting for local AI', 'media transcribe:')):
            print(line, flush=True)
    try:
        return json.loads((r.stdout or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'degraded': True, 'reason': f"FAILED: pokey.py evidence stt (exit {r.returncode}): {(r.stderr or r.stdout or '').strip()[-200:]}"}

def busy(key, minutes):
    return os_lock(key_dir(key) + '.lock', minutes * 60, f'media: another agent is processing this video ({key}); waiting, then reusing its index')

def say_unreadable(f):
    return f"unreadable: {f['reason']}" + ('' if 'ask the tester' in f['reason'] else ', ask the tester for the file')

def v_fetch(link):
    """CLI handler for `evidence fetch <link>`: download/cache media and print summary or JSON."""
    key = key_of(link)
    lk = busy(key, float(arg('--lock-minutes', 90)))
    if not lk:
        raise Busy(f'evidence fetch: {key} is being processed by another agent; run it again later')
    try:
        f = fetch(link, '--refresh' in sys.argv, key)
    finally:
        lk.close()
    if f['kind'] == 'unreadable':
        print(say_unreadable(f))
        return 1
    f['ixDir'] = ix_dir(key)
    if '--json' in sys.argv:
        print(json.dumps(f, ensure_ascii=False, indent=1))
        return 0
    side = ', '.join(f.get('sidecars') or {})
    print(f"fetched {key} via {f['fetcher']}: {f['kind']} {f['bytes'] / 1048576:.1f} MB" + (' (cached)' if f.get('cached') else f" in {f['fetchSec']} s") + (f'; sidecars: {side}' if side else ''))
    return 0

def v_index(link):
    """CLI handler for `evidence index <link>`: run detect, transcribe, and vision stages and build index.md."""
    key, t0 = key_of(link), time.time()
    lk = busy(key, float(arg('--lock-minutes', 90)))
    if not lk:
        raise Busy(f'evidence index: {key} is still being processed by another agent; run it again later')
    try:
        f = fetch(link, '--refresh' in sys.argv, key)
        if f['kind'] == 'unreadable':
            print(say_unreadable(f))
            return 1
        ix, wait, agent = ix_dir(key), float(arg('--wait-minutes', 30)), arg('--agent') or agent_id('main')
        times, notes = {'fetch': 'cached' if f.get('cached') else f"{f['fetchSec']} s"}, []
        for st in ('detect', 'transcribe', 'vision'):
            if st == 'transcribe' and '--no-transcript' in sys.argv:
                times[st] = 'skipped'
                continue
            s0 = time.time()
            try:
                res = stt_stage(key, wait, agent) if st == 'transcribe' else stage(key, st)
            except Exception as e:   # a crashed stage: its part of the index is missing, not empty
                notes.append(f'FAILED {st}: the stage crashed ({type(e).__name__}: {e}): its part of the index is missing, not empty')
                times[st] = 'failed'
                continue
            times[st] = f'{time.time() - s0:.1f} s' + (' (cached)' if res.get('cached') else '')
            if res.get('reason'):
                notes.append(f"{'degraded' if res.get('degraded') else 'note'} {st}: {res['reason']}")
        b = build(key)
    finally:
        lk.close()
    log('media-index', {'key': key, 'fetcher': f['fetcher'], 'tokenCount': b['tokens'], 'sec': int(time.time() - t0)})
    if '--json' in sys.argv:
        print(json.dumps({'key': key, 'fetcher': f['fetcher'], 'index': b['index'], 'tokens': b['tokens'], 'chunks': b['chunks'], 'times': times, 'notes': notes}, ensure_ascii=False))
        return int('failed' in times.values())
    print(f"index {key} ({f['fetcher']}): {b['chunks']} chunks, ~{b['tokens']} tokens, {b['index']} · " + ' · '.join(f'{k} {v}' for k, v in times.items()))
    print('\n'.join(notes + ['']))
    with open(b['index'], encoding='utf-8') as fh:
        print(fh.read())
    return int('failed' in times.values())

def v_write_vision(key):
    """CLI handler for `evidence write-vision <key> --file <items.json>`: persist read keyframes."""
    if not arg('--file'):
        raise Usage('evidence write-vision: <key> --file <items.json> are required')
    w = write_vision(key, arg('--file'), arg('--model'), arg('--tokens'))
    log('media-vision', {'key': key, 'model': w['model'], 'framesRead': w['framesRead'], 'maxFrames': w['maxFrames'], 'imageSpend': w['imageTokens'], 'agentSpend': w['tokens']})
    print(f"vision {key}: {w['items']} items from {w['framesRead']} frames (of {w['maxFrames']} keyframes), ~{w['imageTokens']} image tokens"
          + (f", {w['tokens']} agent tokens" if w['tokens'] else '') + f", {w['unread']} unread · {w['index']}")
    if w['extra']:
        print(f"WARN: {w['extra']} frame(s) read are not the detector's keyframes (vidy reads only those)")
    return 0

def v_status(ref):
    """CLI handler printing cached key, keyDir, and ixDir JSON for a media key or link."""
    if ref:
        k = ref if re.fullmatch(r'[0-9a-f]{16}', ref) else key_of(ref)
        print(json.dumps({'key': k, 'keyDir': key_dir(k), 'ixDir': ix_dir(k)}))
    return 0

def evidence_dir(item, agent):
    r = run([sys.executable, '-X', 'utf8', osp.join(KIT, 'kitlib', 'crafty', 'crafty.py'), 'dir', '-Kind', 'evidence', '-Item', item, '-Agent', agent], timeout=60)   # param-ok: hang bound
    return (r.stdout or '').strip().splitlines()[-1] if not r.returncode and (r.stdout or '').strip() else None

class Busy(Exception):
    pass

class Usage(Exception):
    pass

# ---- cli: stage runner, needs, argv
def stage(key, name):
    """Execute or reuse cached stage output ('detect', 'transcribe', or 'vision') for key."""
    kd, ix = key_dir(key), ix_dir(key)
    fj = load_json(osp.join(kd, 'fetch.json'))
    if not fj or not ix:
        raise FileNotFoundError(f'no fetched file for {key}: run fetch first')
    os.makedirs(ix, exist_ok=True)
    target = osp.join(ix, f'{name}.json')
    old = load_json(target)
    if old is not None and not old.get('degraded') and ('--refresh' not in sys.argv or old.get('by') == 'vidy'):   # a refresh keeps vidy's reading
        if name == 'vision' and '--refresh' in sys.argv:   # ... and lists the new detect's keyframes it has not read
            fresh, same = vision(load_json(osp.join(ix, 'detect.json')) or {'events': []}, fj, ix), lambda q: osp.normcase(osp.abspath(q))
            seen = {same(q) for x in old.get('items') or [] for q in x.get('frames') or []}
            save_json(target, dict(old, pending=[x for x in fresh['pending'] if same(x['file']) not in seen], maxFrames=fresh['maxFrames'], budget=fresh.get('budget')))
        return {'stage': name, 'cached': True, 'reason': old.get('reason', '')}
    info = None if '--refresh' in sys.argv else load_json(osp.join(ix, 'probe.json'))
    if info is None:
        info = probe(fj['file']) if fj['kind'] == 'video' else {'duration': 0, 'width': 0, 'height': 0, 'audio': False}
        save_json(osp.join(ix, 'probe.json'), info)
    t0 = time.time()
    if name == 'detect':
        res = detect(fj['file'], info, ix, fj) if fj['kind'] == 'video' else {'events': [], 'duration': 0, 'counts': {}}
    elif name == 'transcribe':
        res = transcribe(fj['file'], info, fj, ix) if fj['kind'] == 'video' else {'source': 'none', 'segments': []}
    else:
        det = load_json(osp.join(ix, 'detect.json'))
        res = vision(det or {'events': []}, fj, ix)
        if (det is None or det.get('degraded')) and not res.get('pending') and not res.get('items'):   # the frame finder failed: not looked at is not "no pictures"
            res.update(degraded=True, reason='no frames: the detect stage failed, the next index tries again')
    res['stageSec'] = round(time.time() - t0, 1)
    save_json(target, res)
    return {'stage': name, 'sec': res['stageSec'], 'reason': res.get('reason', ''), 'degraded': bool(res.get('degraded')),
            **({'counts': res.get('counts')} if name == 'detect' else {}), **({'segments': len(res.get('segments', []))} if name == 'transcribe' else {}),
            **({'items': len(res.get('items', []))} if name == 'vision' else {})}

def needs(key, name):
    """Does transcribe call the local STT server (so pokey.py takes its lease + gate first)? Cached, sidecar or off -> no."""
    if name != 'transcribe':
        return False
    kd, ix = key_dir(key), ix_dir(key)
    fj = load_json(osp.join(kd, 'fetch.json')) or {}
    old = load_json(osp.join(ix, f'{name}.json') if ix else '')
    if not fj or (old is not None and not old.get('degraded') and '--refresh' not in sys.argv):
        return False
    given = (fj.get('sidecars') or {}).get('transcript')
    if fj.get('kind') != 'video' or given and osp.isfile(given) and parse_jam_transcript(given) or not CFG['stt'].get('baseUrl'):
        return False
    src = osp.join(key_dir(key), 'src')
    vtts = [osp.join(src, f) for f in os.listdir(src) if f.endswith('.vtt')] if osp.isdir(src) else []
    if vtts and parse_vtt(vtts[0]):   # transcribe's own test of a sidecar
        return False
    info = load_json(osp.join(ix, 'probe.json'))
    if info is None:
        info = probe(fj['file'])
        save_json(osp.join(ix, 'probe.json'), info)
    return bool(info.get('audio'))

def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else default

VALUED = ('--key', '--names', '--max-evals', '--space', '--at', '--window', '--frames', '--size', '--out', '--duration', '--model', '--tokens', '--segment', '--file', '--item', '--agent', '--mr', '--prose-ok',
          '--wait-minutes', '--lock-minutes')

def norm_argv(argv):
    """pokey.py evidence passes kit-style switches: -WaitMinutes 5 -> --wait-minutes 5 (any case)."""
    out = []
    for x in argv:
        if re.fullmatch(r'-{1,2}[A-Za-z][A-Za-z-]*', x):
            x = '--' + re.sub(r'(?<=[a-z])(?=[A-Z])', '-', x.lstrip('-')).lower()
        out.append(x)
    return out

def main():
    """CLI dispatcher for pokey video/image evidence commands."""
    sys.argv = [sys.argv[0]] + norm_argv(sys.argv[1:])
    a = [x for i, x in enumerate(sys.argv[1:], 1) if not x.startswith('--') and not (i > 1 and sys.argv[i - 1] in VALUED)]
    if not a:
        print(__doc__)
        return 2
    cmd, rest = a[0], a[1:]
    key = lambda r: r if re.fullmatch(r'[0-9a-f]{16}', r) else key_of(r)
    try:
        if cmd == 'fetch' and rest:
            return v_fetch(rest[0])
        elif cmd == 'index' and rest:
            return v_index(rest[0])
        elif cmd == 'read-chunk' and rest:
            out = arg('--out') or (evidence_dir(arg('--item'), arg('--agent') or agent_id('main')) if arg('--item') else None)
            print('\n'.join(read(key(rest[0]), rest[1] if len(rest) > 1 else None, rest[2] if len(rest) > 2 else None, arg('--at'), arg('--window'),
                                 '--around-error' in sys.argv, int(arg('--frames', 3)), int(arg('--size', 1280)), out)))
        elif cmd == 'frames' and rest:
            print('\n'.join(frames(key(rest[0]), arg('--segment'))))
        elif cmd == 'write-vision' and rest:
            return v_write_vision(key(rest[0]))
        elif cmd == 'doc' and rest:
            return v_doc(key(rest[0]))
        elif cmd == 'status':
            return v_status(rest[0] if rest else None)
        elif cmd == 'feedback' and rest:
            if not arg('--file'):
                raise Usage('evidence feedback: <key> --file <verify.json> are required')
            print('\n'.join(feedback(key(rest[0]), arg('--file'))))
        elif cmd == 'label' and rest:
            fj = load_json(osp.join(key_dir(key(rest[0])), 'fetch.json')) or {}
            if fj.get('file'):   # the detector's masks first: a ticker, an animation or the pointer makes no state
                inf = probe(fj['file'])
                kr = keyframes(fj['file'], inf['width'], inf['height'], inf['duration'])
            print(json.dumps(oracle(fj['file'], inf, masks=kr['masks'], scale=kr['analysis']) if fj.get('file') else [], ensure_ascii=False))
        elif cmd == 'verify' and rest:
            vo = verify(key(rest[0]), arg('--tokens'))
            if '--tune' in sys.argv and any(x.startswith('TUNE ') for x in vo):   # a miss: the parameter search runs at once
                vo += tune(int(arg('--max-evals', 12)))
            print('\n'.join(vo))
        elif cmd == 'tune':
            print('\n'.join(tune(int(arg('--max-evals', 12)), (load_json(arg('--space')) if osp.isfile(arg('--space')) else json.loads(arg('--space'))) if arg('--space') else None, arg('--names').split(',') if arg('--names') else None)))
        elif cmd == 'bench':
            r = bench(arg('--names').split(',') if arg('--names') else None, '--no-crf36' not in sys.argv, '--no-corpus' not in sys.argv, arg('--key'), '--record' in sys.argv)
            if '--json' in sys.argv:
                print(json.dumps(r, ensure_ascii=False))
            else:
                for k, v in r['synthetic'].items():
                    print(f"{k}: recall {v['recall']} key {v['key']} precision {v['precision']} frames {v['n']} images {v['images']} tokens {v['tokens']} {v['ms']} ms/frame" + (f" loading {v['loadingEvents']} event, {v['loadingFrames']} frames" if 'loadingFrames' in v else ''))
                for k, v in r['corpus'].items():
                    print(f'corpus {k}: ' + (v['skipped'] if 'skipped' in v else f"{v['name']}: recall {v['recall']} (was {v['was']}) frames {v['frames']} (fills {v['fills']}) images {v['images']} tokens {v['tokens']} (was {v['tokensWas']}) {v['ms']} ms/frame" + (f" missed {v['missed']}" if v['missed'] else '')))
                print('\n'.join(f'FAIL {x}' for x in r['fails']) or 'bench: pass')
            return 1 if r['fails'] else 0
        elif cmd == 'select' and rest:
            print(json.dumps({'fetcher': select(rest[0]), 'key': key_of(rest[0]), 'link': norm_link(rest[0])}))
        elif cmd in ('detect', 'transcribe', 'vision') and rest:
            print(json.dumps(stage(rest[0], cmd), ensure_ascii=False))
        elif cmd == 'needs' and len(rest) >= 2:
            print(json.dumps({'need': needs(rest[0], rest[1])}))
        elif cmd == 'build' and rest:
            print(json.dumps(build(rest[0])))
        elif cmd == 'window' and len(rest) >= 2:
            print(json.dumps(window(rest[0], rest[1], arg('--at'), arg('--window'), float(arg('--duration', 0)))))
        elif cmd == 'paths' and rest:
            k = key(rest[0])
            ix = ix_dir(k)
            print(json.dumps({'key': k, 'keyDir': key_dir(k), 'ixDir': ix, 'index': osp.join(ix, 'index.md') if ix and osp.isfile(osp.join(ix, 'index.md')) else None}))
        else:
            print(__doc__)
            return 2
    except Usage as e:
        print(e, file=sys.stderr)
        return 2
    except (ValueError, FileNotFoundError, RuntimeError, Busy) as e:
        print(f'evidence {cmd}: {e}' if not str(e).startswith('evidence ') else str(e), file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(kitbag_mod().audited('video.py', sys.argv, main))
