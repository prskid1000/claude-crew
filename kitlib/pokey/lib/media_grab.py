"""media_grab.py (media evidence; port of lib/media_grab.py): a public page's media in a throw-away headless browser (fresh
profile, no login).
  python -X utf8 media_grab.py <url> video [timeoutMs]              -> {"media": ["<m3u8 / mpd / mp4 url>", ...]}
  python -X utf8 media_grab.py <url> image <selector> <out file>    -> {"image": "<src>", "file": "<out file>", "bytes": n}
Called by video.py (fetchers jam-public, image). Exit codes: 0 ok · 1 nothing found / page failed · 2 usage."""
import base64, json, os.path as osp, re, shutil, sys, tempfile, time

SKILLS = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
sys.path[0] = SKILLS   # skills/: _kit + pokey.lib, never this folder

MEDIA = re.compile(r'\.(m3u8|mpd)(\?|$)|\.(mp4|webm|mov)(\?|$)', re.I)
FETCH_JS = """async (s) => { const r = await fetch(s); const b = new Uint8Array(await r.arrayBuffer()); let x = ''
  for (let i = 0; i < b.length; i += 32768) x += String.fromCharCode(...b.subarray(i, i + 32768)); return btoa(x) }"""


def grab(url, mode, a3, a4):
    """Open url in headless Chrome/Edge to extract video stream URLs or capture selector image bytes."""
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME:   # browser.py: the kit's one Chrome / Edge list (CHROME_PATH first)
        return {'error': 'no Chrome/Edge found; set CHROME_PATH'}, 1
    profile = ep.quiet_profile(tempfile.mkdtemp(prefix='media-grab-', dir=b.kit_path('tmp', create=True)))   # arch-ok: dir= is <runtime>/tmp, never the OS temp
    ctx, view = None, b.browser_opts(None)   # the UI checks' viewport (browser defaults, then the browser block)
    try:
        ctx = ep.playwright().chromium.launch_persistent_context(profile, executable_path=b.CHROME, headless=True, viewport={'width': view['width'], 'height': view['height']},
                                                                 args=[*b.QUIET_ARGS, '--mute-audio', '--autoplay-policy=no-user-gesture-required'])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        seen = []
        page.on('request', lambda r: seen.append(r.url) if MEDIA.search(r.url) and r.url not in seen else None)
        page.goto(url, wait_until='domcontentloaded', timeout=45000)   # param-ok: hang bound
        if mode == 'video':
            end = time.time() + int(a3 or 30000) / 1000
            while time.time() < end and not any(re.search(r'\.(m3u8|mpd)', u, re.I) for u in seen):
                b._quiet_call(page.evaluate, "() => { for (const v of document.querySelectorAll('video')) { v.muted = true; v.play?.().catch(() => {}) } }")
                page.wait_for_timeout(1000)
            src = b._quiet_call(page.evaluate, "() => [...document.querySelectorAll('video, video source')].map((v) => v.currentSrc || v.src).filter((s) => s && !s.startsWith('blob:'))") or []
            man = sorted((u for u in seen if re.search(r'\.(m3u8|mpd)', u, re.I)), key=lambda u: 'm3u8' not in u)
            media = list(dict.fromkeys([*man, *src, *seen]))
            return {'media': media}, 0 if media else 1
        page.wait_for_selector(a3, timeout=20000)   # param-ok: hang bound
        src = page.eval_on_selector(a3, '(el) => el.currentSrc || el.src || ""')
        b64 = (b._quiet_call(page.evaluate, FETCH_JS, src) or '') if src else ''
        if not b64:
            return {'image': src, 'error': 'image not downloadable'}, 1
        buf = base64.b64decode(b64)
        with open(a4, 'wb') as h:
            h.write(buf)
        return {'image': src, 'file': a4, 'bytes': len(buf)}, 0
    except Exception as e:
        return {'error': (str(e) or type(e).__name__).split('\n')[0]}, 1
    finally:
        if ctx:
            b._quiet_call(ctx.close)
        shutil.rmtree(profile, ignore_errors=True)


def main(argv):
    """CLI entry point for media_grab.py (<url> video [timeoutMs] | image <selector> <out file>)."""
    url, mode, a3, a4 = (list(argv) + ['', '', '', ''])[:4]
    if not url or mode not in ('video', 'image') or (mode == 'image' and not (a3 and a4)):
        print('usage: media_grab.py <url> video [timeoutMs] | <url> image <selector> <out file>', file=sys.stderr)
        return 0 if url in ('--help', '-?') else 2
    out, code = grab(url, mode, a3, a4)
    print(json.dumps(out, ensure_ascii=False, separators=(',', ':')))
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
