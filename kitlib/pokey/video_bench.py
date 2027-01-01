# video_bench.py: video.py's detector gate (synthetic clips with exact ground truth, the regression corpus) and vidy's verify phase.
# Usage: video.py runs it in its own namespace (_part('bench')): video's names are its names; never imported or run alone.
# Its verbs stay in video.py: bench, label, verify, tune, feedback. Exit codes: none (video.py's).
# Sections: L6-417 bench · L419-715 bench run
import kitbag   # already loaded by video.py's CFG: its _kit hidden-window default covers this part's ffmpeg spawns
# ---- bench: synthetic clips with exact ground truth, the regression corpus, feedback (vidy's verify phase)
SYNTH = 3   # bump when a synthetic clip changes: cached clips are rebuilt
KEY_ITEMS = ('toast:', 'modal:', 'val:', 'st:', 'sel:', 'badge:4', 'r7:amt', 'r15:appr', 'step:Step 2', 'banner', 'det:', 'row:new', 'Rep:', 'Bra:', 'Cha:', 'title:')
SYNTH_Q = ('scroll', 'toast', 'modal', 'typing', 'page', 'dark')   # also encoded at crf 36 (q-<name>)

def synth(out, name, crf=None):
    """One synthetic screen recording (x264, 30 fps) + <name>.gt.json {fps, size, frames, items: {id: [[f0, f1, box]]}, events}.
    An item (a text line, a toast, a typed value) is visible only fully drawn, settled-opaque and inside the viewport."""
    need_cv()
    F, FPS = cv2.FONT_HERSHEY_SIMPLEX, 30
    vis = {}

    def add(f, iid, box):
        vis.setdefault(iid, {})[f] = [int(v) for v in box]

    def text(img, s_, x, y, sc=0.6, col=(40, 40, 40), th=1):
        cv2.putText(img, s_, (int(x), int(y)), F, sc, col, th, cv2.LINE_AA)
        (tw, th_), b = cv2.getTextSize(s_, F, sc, th)
        return [int(x), int(y - th_ - 2), int(x + tw), int(y + b)]

    def pointer(img, x, y):
        q = (np.array([[0, 0], [0, 17], [4, 13], [7, 20], [10, 19], [7, 12], [12, 12]], np.float32) + [x, y]).astype(np.int32)
        cv2.fillPoly(img, [q], (255, 255, 255), cv2.LINE_AA)
        cv2.polylines(img, [q], True, (0, 0, 0), 1, cv2.LINE_AA)

    ease = lambda u: min(1, max(0, u)) ** 2 * (3 - 2 * min(1, max(0, u)))
    lerp = lambda a, b, u: a + (b - a) * u

    def at(t, keys):
        if t <= keys[0][0]:
            return keys[0][1:]
        for (t0, x0, y0), (t1, x1, y1) in zip(keys, keys[1:]):
            if t0 <= t <= t1:
                u = ease((t - t0) / max(1e-6, t1 - t0))
                return lerp(x0, x1, u), lerp(y0, y1, u)
        return keys[-1][1:]

    def chrome(img, title, W, f, dark=False, rec=True):
        H = img.shape[0]
        cv2.rectangle(img, (0, 0), (W, 56), (45, 45, 48) if dark else (60, 90, 160), -1)
        b = text(img, title, 24, 38, 0.9, (230, 230, 230) if dark else (255, 255, 255), 2)
        if rec:
            add(f, 'title:' + title, b)
        cv2.rectangle(img, (0, 56), (220, H), (40, 40, 42) if dark else (232, 234, 238), -1)
        for k, m in enumerate(['Dashboard', 'Orders', 'Invoices', 'Members', 'Settings']):
            bb = text(img, m, 24, 100 + 40 * k, 0.6, (150, 150, 150) if dark else (60, 60, 60))
            if rec:
                add(f, 'menu:' + m, bb)

    blank = lambda W, H, dark=False: np.full((H, W, 3), (30, 30, 30) if dark else (250, 250, 250), np.uint8)

    def lines(img, f, pre, n, y0=110, rec=True):
        for k in range(n):
            b = text(img, f'{pre} {k + 1:02d}: Order {2000 + k * 7} - Main street 6 - EUR {113 + k * 13.5:.2f}', 260, y0 + k * 34)
            if rec and b[1] >= 56 and b[3] <= img.shape[0]:
                add(f, f'{pre}:{k + 1}', b)

    W, H, dur, crf0, events = 1920, 1080, 15, 24, []
    if name == 'scroll':
        doc = np.full((4300, W - 220, 3), 250, np.uint8)
        rows = []
        for k in range(120):
            s_ = f'Row {k + 1:03d}: Order {2000 + k * 7} - Main street 6 - EUR {113 + k * 13.5:.2f}'
            cv2.putText(doc, s_, (40, 60 + k * 34), F, 0.6, (40, 40, 40), 1, cv2.LINE_AA)
            (tw, th_), b = cv2.getTextSize(s_, F, 0.6, 1)
            rows.append((k + 1, 40, 60 + k * 34 - th_ - 2, 40 + tw, 60 + k * 34 + b))
        off = lambda t: 0 if t < 3 else 1300 * ease((t - 3) / 4) if t < 7 else 1300 if t < 10 else 1300 + 750 * (t - 10) if t < 12 else 2800 if t < 16 else 2800 * (1 - ease((t - 16) / 1.5)) if t < 17.5 else 0
        keys = [(0, 900, 600), (2, 1200, 500), (20, 1200, 500)]

        def r(t, f):
            img, o = blank(W, H), int(round(off(t)))
            img[56:H, 220:W] = doc[o:o + H - 56]
            chrome(img, 'Orders', W, f)
            for k, x0, y0, x1, y1 in rows:
                if y0 - o + 56 >= 56 and y1 - o + 56 <= H:
                    add(f, f'row:{k}', [x0 + 220, y0 - o + 56, x1 + 220, y1 - o + 56])
            pointer(img, *at(t, keys))
            return img
        dur, events = 20, [['scroll', 3, 7], ['scroll', 10, 12], ['scroll', 16, 17.5]]
    elif name == 'toast':
        keys = [(0, 700, 700), (4.3, 1500, 300), (5, 1500, 300), (9, 900, 600), (10.7, 1000, 200), (15, 1000, 200)]

        def r(t, f):
            img = blank(W, H)
            chrome(img, 'Invoices', W, f)
            lines(img, f, 'Inv', 18)
            cv2.rectangle(img, (1400, 270), (1600, 320), (60, 140, 60), -1)
            add(f, 'btn:save', text(img, 'Save', 1470, 303, 0.7, (255, 255, 255), 2))
            for t0, t1, fin, fout, box, msg, col, iid in ((5.0, 8.3, 0.25, 0.3, None, 'Invoice 919 saved successfully', (50, 50, 50), 'toast:saved'),
                                                         (11.0, 12.2, 0.15, 0.15, (W - 520, 70), 'Error: saving failed (code 500)', (40, 40, 200), 'toast:error')):
                if t0 <= t < t1:
                    if box is None:   # slides in from the right, stays, fades
                        x = int(lerp(W, W - 460, ease((t - t0) / fin)))
                        a, (bx, by_) = (1.0 if t < t1 - fout else (t1 - t) / fout), (x, H - 120)
                        ok = t >= t0 + fin
                    else:
                        a, (bx, by_) = min(1, (t - t0) / fin, (t1 - t) / fout), box
                        ok = True
                    ov = img.copy()
                    cv2.rectangle(ov, (bx, by_), (bx + (420 if box is None else 480), by_ + (70 if box is None else 60)), col, -1)
                    bb = text(ov, msg, bx + 20, by_ + (43 if box is None else 38), 0.65, (255, 255, 255))
                    img[:] = cv2.addWeighted(ov, a, img, 1 - a, 0)
                    if a >= 0.95 and ok:
                        add(f, iid, bb)
            pointer(img, *at(t, keys))
            return img
        events = [['toast', 5.0, 8.3], ['toast', 11.0, 12.2]]
    elif name == 'ticker':   # a recorder's timer ticking all along; a toast that holds while the page changes under it
        keys = [(0, 700, 700), (3.5, 1500, 300), (4, 1500, 300), (8, 900, 600), (14, 900, 600)]

        def r(t, f):
            img = blank(W, H, True)
            inv = t >= 5.5
            chrome(img, 'Invoices' if inv else 'Orders', W, f, dark=True)
            for k in range(18):
                pre = 'Inv' if inv else 'Ord'
                add(f, f'{pre}:{k + 1}', text(img, f'{pre} {k + 1:02d}: Order {2000 + k * 7} - EUR {113 + k * 13.5:.2f}', 260, 110 + k * 34, 0.6, (170, 170, 170)))
            if inv:
                cv2.rectangle(img, (1400, 860), (1900, 1010), (70, 70, 74), -1)
                add(f, 'panel:total', text(img, 'Total due: EUR 4,120.50', 1420, 900, 0.65, (220, 220, 220)))
            cv2.rectangle(img, (1400, 270), (1600, 320), (60, 140, 60), -1)
            add(f, 'btn:save', text(img, 'Save', 1470, 303, 0.7, (255, 255, 255), 2))
            text(img, f'REC 00:{int(t):02d}', W // 2 - 50, H - 12, 0.6, (200, 200, 200))   # the ticker: never an item
            if 4.0 <= t < 9.0:
                a = min(1.0, (t - 4.0) / 0.2, (9.0 - t) / 0.2)
                ov = img.copy()
                cv2.rectangle(ov, (1440, 930), (1860, 1000), (70, 150, 60), -1)
                bb = text(ov, 'Order 279 saved successfully', 1460, 972, 0.65, (255, 255, 255))
                img[:] = cv2.addWeighted(ov, a, img, 1 - a, 0)
                if a >= 0.95:
                    add(f, 'toast:saved', bb)
            pointer(img, *at(t, keys))
            return img
        dur, events = 14, [['toast', 4.0, 9.0]]
    elif name == 'modal':
        keys = [(0, 600, 800), (3.5, 1500, 290), (4, 1500, 290), (6, 960, 560), (6.8, 960, 560), (8.5, 1100, 700), (9, 1100, 700), (15, 800, 900)]

        def r(t, f):
            img = blank(W, H)
            chrome(img, 'Members', W, f)
            lines(img, f, 'Mbr', 15, rec=not (4 <= t < 9.15))
            if t >= 9.15:
                add(f, 'row:new', text(img, 'Mbr 16: New member Salvatori added', 260, 620, 0.6, (20, 120, 20)))
            cv2.rectangle(img, (1400, 270), (1600, 320), (160, 90, 60), -1)
            b = text(img, 'Add member', 1440, 303, 0.7, (255, 255, 255), 2)
            if not (4 <= t < 9.15):
                add(f, 'btn:add', b)
            if 4 <= t < 9.15:
                u = ease((t - 4) / 0.2) if t < 9 else 1 - (t - 9) / 0.15
                m = (img.astype(np.float32) * (1 - 0.5 * u)).astype(np.uint8)
                sc = 0.9 + 0.1 * u
                mw, mh = int(700 * sc), int(420 * sc)
                x0, y0 = (W - mw) // 2, (H - mh) // 2
                cv2.rectangle(m, (x0, y0), (x0 + mw, y0 + mh), (255, 255, 255), -1)
                if u >= 0.95:
                    add(f, 'modal:title', text(m, 'Add member', x0 + 30, y0 + 50, 0.9, (30, 30, 30), 2))
                    add(f, 'modal:name', text(m, 'Name:  Salvatori', x0 + 30, y0 + 130, 0.65))
                    add(f, 'modal:lic', text(m, 'Member no:', x0 + 30, y0 + 190, 0.65))
                    if t >= 7:
                        add(f, 'modal:err', text(m, 'Member no is a required field', x0 + 30, y0 + 230, 0.6, (30, 30, 210)))
                    cv2.rectangle(m, (x0 + mw - 180, y0 + mh - 80), (x0 + mw - 30, y0 + mh - 30), (60, 140, 60), -1)
                    add(f, 'modal:ok', text(m, 'Save', x0 + mw - 135, y0 + mh - 45, 0.7, (255, 255, 255), 2))
                img = m if t < 9 else cv2.addWeighted(m, u, img, 1 - u, 0)
            pointer(img, *at(t, keys))
            return img
        events = [['modal', 4, 9.15]]
    elif name == 'typing':
        s1, s2, rng = 'qa.tester@example.com', '********', np.random.default_rng(1)
        t1, t2 = [2.3], [7.0]
        for _ in s1[1:]:
            t1.append(t1[-1] + float(rng.uniform(0.08, 0.22)))
        for _ in s2[1:]:
            t2.append(t2[-1] + float(rng.uniform(0.08, 0.2)))
        keys = [(0, 1200, 800), (1.5, 700, 342), (6.4, 700, 342), (6.7, 700, 442), (15, 700, 442)]

        def r(t, f):
            img = blank(W, H)
            chrome(img, 'Sign in', W, f)
            add(f, 'lbl:user', text(img, 'User name', 500, 320))
            add(f, 'lbl:pw', text(img, 'Password', 500, 420))
            for y in (330, 430):
                cv2.rectangle(img, (500, y), (1000, y + 40), (150, 150, 150), 1)
            n1, n2 = sum(1 for x in t1 if x <= t), sum(1 for x in t2 if x <= t)
            if n1:
                b = text(img, s1[:n1], 510, 358, 0.65)
                if n1 == len(s1):
                    add(f, 'val:user', b)
            if n2:
                b = text(img, s2[:n2], 510, 458, 0.65)
                if n2 == len(s2):
                    add(f, 'val:pw', b)
            foc = 1 if 2.0 <= t < 6.7 else (2 if t >= 6.7 else 0)
            if foc and int(t / 0.53) % 2 == 0:   # a blinking caret
                s_, y = (s1[:n1], 336) if foc == 1 else (s2[:n2], 436)
                x = 510 + (cv2.getTextSize(s_, F, 0.65, 1)[0][0] if s_ else 0) + 2
                cv2.line(img, (x, y), (x, y + 28), (20, 20, 20), 1)
            pointer(img, *at(t, keys))
            return img
        events = [['typing', 2.3, t1[-1]], ['typing', 7.0, t2[-1]]]
    elif name == 'spinner':
        keys = [(0, 900, 700), (1.6, 300, 150), (2, 300, 150), (6, 1100, 800), (40, 1100, 800)]

        def r(t, f):
            img = blank(W, H)
            chrome(img, 'Reports', W, f)
            cv2.rectangle(img, (260, 120), (420, 170), (60, 90, 160), -1)
            add(f, 'btn:load', text(img, 'Load', 300, 153, 0.7, (255, 255, 255), 2))
            st = 'Step 1 of 3' if t < 17 else 'Step 2 of 3'
            b = text(img, st, 1650, 100, 0.6, (90, 90, 90))
            if 2 <= t < 32:
                add(f, 'step:' + st, b)
                cv2.rectangle(img, (260, 200), (1860, 260), (230, 240, 250), -1)
                add(f, 'banner', text(img, 'Loading report, please wait...', 340, 238, 0.65, (90, 60, 30)))
                cv2.ellipse(img, (300, 230), (16, 16), (t * 360) % 360, 0, 270, (200, 120, 40), 3, cv2.LINE_AA)
                for k in range(8):   # skeleton shimmer
                    y, cx = 300 + k * 50, int(260 + ((t * 600 + k * 90) % 1600))
                    cv2.rectangle(img, (260, y), (1600, y + 26), (225, 225, 225), -1)
                    cv2.rectangle(img, (max(260, cx - 80), y), (min(1600, cx + 80), y + 26), (240, 240, 240), -1)
            elif t >= 32:
                lines(img, f, 'Rep', 10, y0=230)
            pointer(img, *at(t, keys))
            return img
        dur, events = 40, [['loading', 2, 32], ['change', 17, 17]]
    elif name == 'page':
        keys = [(0, 900, 700), (3.6, 1450, 295), (4, 1450, 295), (5.5, 1200, 600), (7.6, 300, 140), (8, 300, 140), (12, 600, 500)]

        def r(t, f):
            img = blank(W, H)
            if t < 4 or t >= 8.1:
                chrome(img, 'Orders', W, f)
                lines(img, f, 'Ord', 20)
                cv2.rectangle(img, (1400, 270), (1600, 320), (60, 90, 160), -1)
                add(f, 'btn:open', text(img, 'Open 2001', 1420, 303, 0.7, (255, 255, 255), 2))
            elif t >= 4.1:   # 4.0-4.1: a white flash
                chrome(img, 'Order 2001', W, f, rec=t >= 5.0)
                if t >= 4.4:
                    for k, s_ in enumerate(['Customer: Example Foods Ltd', 'Start: 21/10/2026 09:00 Room 12', 'End: 21/10/2026 17:00 Room 34', 'Rate: EUR 604.80', 'Status: Approved']):
                        b = text(img, s_, 260, 120 + 40 * k, 0.7, (30, 30, 30))
                        if t >= 5.0:
                            add(f, f'det:{k}', b)
                if t >= 5.0:
                    cv2.rectangle(img, (1000, 120), (1700, 600), (180, 200, 220), -1)
                    cv2.line(img, (1000, 120), (1700, 600), (120, 140, 160), 3)
                    add(f, 'det:map', text(img, 'Site map', 1300, 370, 0.9, (60, 60, 60), 2))
                cv2.rectangle(img, (260, 360), (420, 400), (120, 120, 120), -1)
                b = text(img, 'Back', 300, 388, 0.7, (255, 255, 255), 2)
                if t >= 5.0:
                    add(f, 'btn:back', b)
            pointer(img, *at(t, keys))
            return img
        dur, events = 12, [['page', 4, 5.0], ['page', 8, 8.1]]
    elif name == 'cursor':
        rng = np.random.default_rng(3)
        pts = [(0, 900, 600)] + [(k * 0.5, float(rng.uniform(250, 1850)), float(rng.uniform(80, 1050))) for k in range(1, 30)]

        def r(t, f):
            img = blank(W, H)
            chrome(img, 'Dashboard', W, f)
            lines(img, f, 'Dash', 25)
            pointer(img, *at(t, pts))
            return img
    elif name == 'dark':
        keys = [(0, 900, 700), (3.6, 1500, 295), (4, 1500, 295), (7.6, 700, 245), (8, 700, 245), (15, 900, 900)]

        def r(t, f):
            img = blank(W, H, True)
            chrome(img, 'Settings', W, f, dark=True)
            for k in range(12):
                y0 = 110 + k * 40
                if k == 3 and t >= 8:   # a selected row: +10 grey levels
                    cv2.rectangle(img, (240, y0 - 26), (1300, y0 + 12), (40, 40, 40), -1)
                add(f, f'set:{k}', text(img, f'Setting {k + 1:02d}: notifications for group {k + 3}', 260, y0, 0.6, (110, 110, 110)))
            if t >= 8:
                add(f, 'sel:row4', [240, 204, 1300, 242])
            st = 'Saving...' if 4 <= t < 5 else ('Saved' if t >= 5 else '')
            if st:
                add(f, 'st:' + st, text(img, st, 1640, 300, 0.6, (90, 90, 90)))
            cv2.rectangle(img, (1400, 270), (1600, 320), (60, 60, 64), -1)
            add(f, 'btn:save', text(img, 'Save', 1470, 303, 0.7, (170, 170, 170)))
            badge = '3' if t < 11 else '4'
            cv2.circle(img, (1800, 28), 14, (55, 55, 58), -1)
            add(f, 'badge:' + badge, text(img, badge, 1793, 36, 0.55, (150, 150, 150)))
            pointer(img, *at(t, keys))
            return img
        crf0, events = 30, [['change', 4, 4], ['change', 5, 5], ['change', 8, 8], ['change', 11, 11]]
    elif name == 'text4k':
        W, H, dur = 3840, 2160, 12
        keys = [(0, 2000, 1500), (3.6, 2600, 700), (4, 2600, 700), (12, 2600, 1200)]

        def r(t, f):
            img = blank(W, H)
            chrome(img, 'Invoices', W, f)
            for k in range(40):
                amt = '1,240.50' if k == 7 and t >= 4 else '1,204.50'
                stt = 'Approved' if k == 15 and t >= 8 else 'Pending'
                b = text(img, f'INV-{5231600 + k}   13/10/2026   EUR {amt}   {stt}', 300, 140 + k * 26, 0.5)
                add(f, f'r{k}' + (':amt' if k == 7 and t >= 4 else '') + (':appr' if k == 15 and t >= 8 else ''), b)
            pointer(img, *at(t, keys))
            return img
        events = [['change', 4, 4], ['change', 8, 8]]
    elif name == 'fade':
        def pg(title, n, f, rec):
            img = blank(W, H)
            chrome(img, title, W, f, rec=rec)
            lines(img, f, title[:3], n, rec=rec)
            return img

        def r(t, f):
            if t < 4:
                return pg('Alpha', 14, f, True)
            if t < 5:
                u = t - 4
                return cv2.addWeighted(pg('Bravo', 18, f, u >= 0.95), u, pg('Alpha', 14, f, u <= 0.05), 1 - u, 0)
            if t < 8:
                return pg('Bravo', 18, f, True)
            if t < 8.5:
                return (pg('Bravo', 18, f, False).astype(np.float32) * (1 - (t - 8) / 0.5)).astype(np.uint8)
            if t < 9:
                return (pg('Charlie', 10, f, False).astype(np.float32) * ((t - 8.5) / 0.5)).astype(np.uint8)
            return pg('Charlie', 10, f, True)
        dur, events = 12, [['fade', 4, 5], ['fade', 8, 9]]
    else:
        raise ValueError(f'unknown synthetic clip {name}')
    tag = name if crf is None else f'q-{name}'
    n = int(round(dur * FPS))
    pr = subprocess.Popen([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
                           '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf or crf0), '-pix_fmt', 'yuv420p', osp.join(out, tag + '.tmp.mp4')], stdin=subprocess.PIPE)
    for f in range(n):
        pr.stdin.write(r(f / FPS, f).tobytes())
    pr.stdin.close()
    if pr.wait():
        raise RuntimeError(f'bench: ffmpeg made no clip {tag} (exit {pr.returncode})')
    os.replace(osp.join(out, tag + '.tmp.mp4'), osp.join(out, tag + '.mp4'))
    items = {}
    for iid, fr in vis.items():
        segs = []
        for k in sorted(fr):
            if segs and segs[-1][1] == k - 1 and segs[-1][2] == fr[k]:
                segs[-1][1] = k
            else:
                segs.append([k, k, fr[k]])
        items[iid] = segs
    save_json(osp.join(out, tag + '.gt.json'), {'fps': FPS, 'size': [W, H], 'frames': n, 'items': items, 'events': events, 'synth': SYNTH})
    return osp.join(out, tag + '.mp4')

def score_synth(frames, gt, evs):
    """Item recall (items fully shown in >= 1 kept frame / all), key-item recall (the event items), precision (kept frames that
    add >= 1 new item, time order), frames inside a loading window, and label checks."""
    fps, idx, seen, useful = gt['fps'], gt['items'], set(), 0
    for t in sorted(frames):
        f = min(int(round(t * fps)), gt['frames'] - 1)
        s_ = {iid for iid, segs in idx.items() if any(a <= f <= b for a, b, _ in segs)}
        useful += bool(s_ - seen)
        seen |= s_
    key = {i for i in idx if i.startswith(KEY_ITEMS)}
    out = {'n': len(frames), 'recall': round(len(seen & set(idx)) / max(1, len(idx)), 3), 'key': round(len(seen & key) / len(key), 3) if key else 1.0,
           'precision': round(useful / max(1, len(frames)), 3), 'missed': sorted(key - seen)[:8]}
    for e in gt['events']:
        if e[0] == 'loading':
            out['loadingFrames'] = sum(1 for t in frames if e[1] <= t <= e[2])
            out['loadingEvents'] = sum(1 for x in evs if x['kind'] == 'animated' and x['t0'] < e[2] and x['t1'] > e[1])
    out['toasts'] = sum(1 for x in evs if x['kind'] == 'toast')
    out['animated'] = sum(1 for x in evs if x['kind'] == 'animated')
    return out

def corpus_file():   # durable (<state>/media/): the corpus outlives a runtime wipe
    return osp.join(osp.dirname(kitbag_mod().kit_path('signals')), 'media', 'corpus.json')

def corpus_update(change, by):
    """change(corpus dict) on a fresh read under corpus.json's lock, then saved: parallel feedbacks and bench --record never drop an entry."""
    lk = os_lock(corpus_file() + '.lock', 60)
    if not lk:
        raise RuntimeError(f'corpus.json is locked by another {by} for 60 s')
    try:
        cj = load_json(corpus_file(), {}) or {}
        out = change(cj)
        save_json(corpus_file(), cj)
        return out
    finally:
        lk.close()

def state_recall(r, states, path):
    """A labelled state (t0, t1, what) is shown when a kept frame falls in its window (+-0.3 s) or one kept frame shows >= fill_cover
    (98%) of its middle frame's content (the same screen kept at another time: a revisit)."""
    hit, w, h = [], *r['analysis']
    for st in states:
        t0, t1 = float(st[0]), float(st[1])
        ok = any(t0 - 0.3 <= c['t'] <= t1 + 0.3 and not c.get('dl') for c in r['kept'])   # a delta in the window: its base + crops must show it
        if not ok:
            fr = next(decode_at(path, w, h, (t0 + t1) / 2), None)
            ok = fr is not None and r['shown']((t0 + t1) / 2, cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)) >= KP['fill_cover']
        hit.append(ok)
    miss = [list(st[:2]) for st, ok in zip(states, hit) if not ok]
    return round(sum(hit) / max(1, len(hit)), 3), miss

def expect_met(evs, x):
    """A labelled event check {kind, t0, t1, [box], [minSec], [absent]}: an event of that kind overlaps [t0, t1] (inside box, lasting
    >= minSec); absent: true wants none."""
    def inside(b, o):
        return bool(b) and o[0] <= b[0] and o[1] <= b[1] and b[2] <= o[2] and b[3] <= o[3]
    return any(e.get('kind') == x['kind'] and e.get('t0', 0) <= x['t1'] and e.get('t1', 0) >= x['t0'] and (not x.get('box') or inside(e.get('box'), x['box']))
               and e.get('t1', 0) - e.get('t0', 0) >= float(x.get('minSec', 0)) for e in evs)

def bench_clip(out, n, crf):
    """Generate/load synthetic benchmark clip n and evaluate keyframe detector score metrics."""
    tag = n if crf is None else f'q-{n}'
    v, g = osp.join(out, tag + '.mp4'), load_json(osp.join(out, tag + '.gt.json'))
    if not (g and g.get('synth') == SYNTH and osp.isfile(v)):
        v = synth(out, n, crf)
        g = load_json(osp.join(out, tag + '.gt.json'))
    r = keyframes(v, g['size'][0], g['size'][1], g['frames'] / g['fps'])
    return tag, dict(score_synth([c['t'] for c in r['kept']], g, r['events']), ms=r['ms_per_frame'], tokens=sum(x['tokens'] for x in r['images']), images=len(r['images']), dupes=sum(1 for a, b in zip(r['kept'], r['kept'][1:]) if b['t'] - a['t'] < 0.05))

# ---- bench run: the gate, corpus eviction, the oracle, verify, tune, feedback
def bench(names=None, crf36=True, corpus=True, only=None, record=False):
    """The detector gate: synthetic clips (generated once per SYNTH into the cache) + their crf-36 variants, then every corpus
    clip whose media is cached. Exit 1 when a synthetic gate fails or a corpus clip's recall drops below its recorded value."""
    need_cv()
    res, fails = {'synthetic': {}, 'corpus': {}}, []
    out = osp.join(cache_root(), f'_bench-v{SYNTH}')
    os.makedirs(out, exist_ok=True)
    clips = [(n, None) for n in (names or ['scroll', 'toast', 'modal', 'typing', 'spinner', 'page', 'cursor', 'dark', 'text4k', 'fade', 'ticker'])]
    clips += [(n, 36) for n, _ in list(clips) if crf36 and n in SYNTH_Q]
    import concurrent.futures as cf
    import psutil
    fits = int(psutil.virtual_memory().available / 2 ** 30 / 1.5)   # param-ok: ~1.5 GB a clip, so a full machine runs one
    with cf.ProcessPoolExecutor(max_workers=max(1, min(len(clips), (os.cpu_count() or 2) // 2, 8, fits))) as ex:   # one clip per process
        done = list(ex.map(bench_clip, [out] * len(clips), [n for n, _ in clips], [c for _, c in clips])) if not only else []
    for (n, crf), (tag, sc) in zip(clips, done):
        res['synthetic'][tag] = sc
        if sc['recall'] < 1 or sc['key'] < 1:
            fails.append(f"{tag}: recall {sc['recall']} key {sc['key']} (missed {', '.join(sc['missed'])})")
        if n == 'spinner' and (sc.get('loadingEvents') != 1 or sc.get('loadingFrames', 9) > 3):
            fails.append(f"{tag}: loading = {sc.get('loadingEvents')} animated events, {sc.get('loadingFrames')} frames (want 1, <= 3)")
        if n == 'dark' and sc['toasts']:
            fails.append(f'{tag}: a dark-theme highlight labelled toast')
        if tag == 'toast' and sc['toasts'] < 2:
            fails.append(f"{tag}: {sc['toasts']} toasts labelled (want 2)")
        if tag == 'ticker' and (sc['toasts'] != 1 or sc['animated']):
            fails.append(f"{tag}: {sc['toasts']} toasts (want 1 over the page change), {sc['animated']} animated events (want 0: a timer ticks)")
        if sc['dupes']:
            fails.append(f"{tag}: one frame kept twice ({sc['dupes']}x)")
    clean = [v for k, v in res['synthetic'].items() if not k.startswith('q-')]
    if clean and sum(v['precision'] for v in clean) / len(clean) < 0.85:   # coverage first (fillCoverage 0.99): a half-built or paused screen costs a frame
        fails.append(f"synthetic precision {sum(v['precision'] for v in clean) / len(clean):.3f} < 0.85")
    cj, upd = load_json(corpus_file(), {}) or {}, {}
    for key, e in sorted(cj.items()) if corpus else []:
        if only and key != only:
            continue
        lab = load_json(e.get('labels') or '', {}) or {}
        if e.get('media') == 'evicted':
            res['corpus'][key] = {'skipped': f"media evicted (newest media.corpus.keep kept); re-fetch: pokey.py evidence index {e.get('link')}"}
            continue
        if not osp.isfile(e.get('file') or '') or not lab.get('states'):
            res['corpus'][key] = {'skipped': 'media or labels not cached here'}
            continue
        info = probe(e['file'])
        r = keyframes(e['file'], info['width'], info['height'], info['duration'])
        rec, miss = state_recall(r, lab['states'], e['file'])
        anim = [x for x in lab.get('animations') or []]   # [t0, t1, max frames]
        waste = [a for a in anim if sum(1 for c in r['kept'] if a[0] <= c['t'] <= a[1]) > a[2]]
        wrong = [x for x in lab.get('expect') or [] if expect_met(r['events'], x) == bool(x.get('absent'))]
        dupes = [round(b['t'], 2) for a, b in zip(r['kept'], r['kept'][1:]) if b['t'] - a['t'] < 0.05]
        tok = sum(x['tokens'] for x in r['images'])
        res['corpus'][key] = {'name': e.get('name'), 'recall': rec, 'was': e.get('recall'), 'frames': len(r['kept']), 'fills': len(r['fills']), 'missed': miss[:12],
                              'images': len(r['images']), 'tokens': tok, 'tokensWas': e.get('tokens'),
                              'waste': waste, 'wrong': wrong, 'dupes': dupes, 'ms': r['ms_per_frame']}
        if wrong or dupes:
            fails.append(f"corpus {key}: " + '; '.join([f"event {'present' if x.get('absent') else 'missing'}: {x}" for x in wrong] + ([f'one frame twice at {dupes}'] if dupes else [])))
        if e.get('recall') is not None and rec < float(e['recall']):
            fails.append(f"corpus {key} ({e.get('name')}): recall {rec} < {e['recall']} recorded")
        if e.get('tokens') is not None and tok > int(e['tokens']):
            fails.append(f"corpus {key} ({e.get('name')}): {tok} image tokens > {e['tokens']} recorded")
        if len(waste) > int(e.get('waste', len(waste))):
            fails.append(f"corpus {key}: {len(waste)} animation windows over their frame cap (was {e.get('waste')}): {waste}")
        if record and not (e.get('recall') is not None and rec < float(e['recall'])) and len(waste) <= int(e.get('waste', len(waste))):   # never lowers a baseline
            upd[key] = dict(recall=rec, waste=len(waste), pipe=PIPE, tokens=min(tok, int(e.get('tokens') or tok)), status='passed' if rec >= 1 and not waste else 'open', checked=time.strftime('%Y-%m-%d'))
    if only and 'recall' not in res['corpus'].get(only, {}):   # a pass that checked nothing
        fails.append(f"nothing checked: corpus {only}: {res['corpus'].get(only, {}).get('skipped') or 'not in ' + corpus_file()}")
    if upd:   # the run took minutes: merge into the current file, never write the start-of-run copy back
        corpus_update(lambda cur: [cur[k].update(u) for k, u in upd.items() if isinstance(cur.get(k), dict)], 'bench --record')
    res['fails'] = fails
    return res

def evict(cj):
    """Keep the cached media of the newest media.corpus.keep clips (pinned ones aside); older clips keep their labels and
    feedback rows, lose their cached media and are marked media: evicted (the gate skips them)."""
    c = CFG['corpus']
    pin = {str(x) for x in c.get('pin') or []}
    live = sorted((k for k, e in cj.items() if e.get('media') != 'evicted' and k not in pin and e.get('link') not in pin), key=lambda k: cj[k].get('added', ''))
    gone = live[:max(0, len(live) - int(c['keep']))]
    for k in gone:
        kd = key_dir(k)
        for x in os.listdir(kd) if osp.isdir(kd) else []:
            if x not in ('labels.json', 'fetch.json'):   # a local file the fetcher only pointed at is never ours to delete
                shutil.rmtree(osp.join(kd, x), ignore_errors=True) if osp.isdir(osp.join(kd, x)) else os.remove(osp.join(kd, x))
        cj[k]['media'] = 'evicted'
    return gone

def media_state(name):   # durable local files (<state>/media/): never in git
    return osp.join(osp.dirname(corpus_file()), name)

TUNED = {}

def tuned():
    """The parameters `tune` applied (<state>/media/params.json, active), else none; KIT_MEDIA_PARAMS (JSON) on top (tune's trials)."""
    if 'p' not in TUNED:
        try:
            j = load_json(media_state('params.json'), {}) or {}
        except Exception:   # a bare copy without kitbag: defaults
            j = {}
        TUNED['p'] = (j.get('params') or {}) if j.get('active') else {}
    return dict(TUNED['p'], **json.loads(os.environ.get('KIT_MEDIA_PARAMS') or '{}'))

def gray_frames(path, w, h, fps):
    """Stream scaled grayscale uint8 frames from video path via ffmpeg."""
    p = subprocess.Popen([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-i', path, '-vf', f'fps={fps},scale={w}:{h}', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=w * h * 4)
    try:
        while True:
            b = p.stdout.read(w * h)
            if len(b) < w * h:
                break
            yield np.frombuffer(b, np.uint8).reshape(h, w)
    finally:
        p.stdout.close()
        p.wait()

def oracle(path, info, fps=30, hold=0.3, px=24, masks=None, scale=None):
    """The labelling oracle (zero tokens, slow): every frame at up to 30 fps, full resolution; a state = a screen held >= 0.3 s
    (nothing moves > 24 levels except a pointer-sized blob), judged once per hold; a new state when it differs from the last state
    outside the pointer. masks + scale: the detector's per-0.5 s (ticker blocks, pointer boxes) at its analysis size: changes
    there make no state (a clock, the pointer). A change of < 400 px or of low contrast is `ambiguous`."""
    need_cv()
    W, H = info['width'] - info['width'] % 2, info['height'] - info['height'] % 2
    cur, kern = max(24, int(26 * max(W, H) / 1920)), np.ones((3, 3), np.uint8)
    ign_c = {}

    def ign_at(t):   # the masked pixels at t (full size), or None
        k = min(len(masks) - 1, int(t * 2)) if masks else -1
        if k < 0:
            return None
        if k not in ign_c:
            am, cb = masks[k][3], masks[k][1]   # the ticker only: an animation can hide a real state
            m = cv2.resize(am.astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST) > 0
            sx, sy = W / scale[0], H / scale[1]
            for x0, y0, x1, y1 in cb:
                m[max(0, int(y0 * sy) - 6):int(y1 * sy) + 6, max(0, int(x0 * sx) - 6):int(x1 * sx) + 6] = True
            if len(ign_c) > 4:
                ign_c.clear()
            ign_c[k] = m
        return ign_c[k]

    def moved(a, b, ign=None):   # changed pixels, 0 when only one or two pointer-sized blobs moved
        m = cv2.threshold(cv2.absdiff(a, b), px, 255, cv2.THRESH_BINARY)[1]
        if ign is not None:
            m[ign] = 0
        n = cv2.countNonZero(m)
        if 0 < n <= 4 * cur * cur:
            k, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(m, kern), 8)
            if k - 1 <= 2 and all(x[2] <= cur and x[3] <= 1.5 * cur for x in st[1:]) and (k - 1 == 2 or n < 0.5 * cur * cur):
                return 0, m
        return n, m
    states, prev, since, last, judged, t_last, jg = [], None, 0.0, None, None, 0.0, None
    for i, g in enumerate(gray_frames(path, W, H, fps)):
        t = i / fps
        if prev is not None and moved(g, prev)[0]:
            since = t
        prev = g
        if t - since + 1e-6 < hold:
            continue
        if judged == since and moved(g, jg, ign_at(t))[0] < 400:   # judged once per hold: codec drift adds no state, a slow fade's end does
            states[-1][1] = round(t, 2)
            continue
        judged, jg = since, g
        if last is None:
            states.append([round(since, 2), round(t, 2), 'start'])
            last, t_last = g, t
            continue
        ia, ib = ign_at(t), ign_at(t_last)
        n, m = moved(g, last, ia if ib is None else (ib if ia is None else ia | ib))
        if n >= 30:   # fewer: codec drift, never a state
            lo = n < 400 or int(cv2.absdiff(g, last)[m > 0].max()) < 2 * px
            states.append([round(since, 2), round(t, 2), f'{n} px changed' + (' (ambiguous)' if lo else '')])
            last, t_last = g, t
        else:
            states[-1][1] = round(t, 2)
    return states

def verify(key, tokens=None):
    """oracle -> the detector's keyframes -> feedback, all by script: misses written, ambiguous ones listed for vidy."""
    t0 = time.time()
    kd = key_dir(key)
    fj = load_json(osp.join(kd, 'fetch.json'))
    if not fj or fj.get('kind') != 'video':
        raise FileNotFoundError(f'no indexed video for {key}: run pokey.py evidence index <link> first')
    info = probe(fj['file'])
    r = keyframes(fj['file'], info['width'], info['height'], info['duration'])
    t1 = time.time()
    states = oracle(fj['file'], info, masks=r['masks'], scale=r['analysis'])
    rec, miss = state_recall(r, states, fj['file'])
    amb = {tuple(st[:2]) for st in states if 'ambiguous' in st[2]}
    vf, old = osp.join(kd, 'verify.json'), load_json(osp.join(kd, 'labels.json'), {}) or {}
    save_json(vf, {'name': osp.basename(fj.get('link') or key)[:80], 'states': states, 'tokens': int(tokens or 0), 'by': 'oracle',
                   'animations': old.get('animations') or [], 'expect': old.get('expect') or [],   # hand-set checks outlive a re-label
                   'findings': [{'kind': 'missed', 't0': a, 't1': b, 'note': 'an oracle state with no keyframe' + (' (ambiguous: vidy confirms)' if (a, b) in amb else '')} for a, b in miss]})
    out = feedback(key, vf)
    log('media-verify', {'key': key, 'states': len(states), 'missed': len(miss), 'frames': len(r['kept']), 'fills': len(r['fills']), 'detectSec': round(t1 - t0, 1),
                         'labelSec': round(time.time() - t1, 1), 'tokenCount': int(tokens or 0)})
    return [f'oracle {key}: {len(states)} states ({len(amb)} ambiguous) in {time.time() - t1:.0f} s · state recall {rec}, detect {t1 - t0:.0f} s'] + out + \
        ([f"ambiguous misses: vidy confirms only {', '.join(f'{a:g}-{b:g}' for a, b in am[:12])} (cap media.vidy.labelTokens)"] if (am := sorted(x for x in amb if list(x) in miss)) else [])

TUNE_SPACE = {'state_cover': [0.97, 0.995], 'fill_cover': [0.97, 0.99], 'gain_min': [1.0, 3.0], 'tau0': [10, 16],
              'settle': [0.2, 0.5], 'blk_px': [1, 3]}

def tune(max_evals=12, space=None, names=None):
    """Coordinate descent over the detector's parameters against the synthetic gate + the cached corpus. The best set that keeps
    every gate (no clip drops) is saved to <state>/media/params.json; it applies (active) only when every corpus clip reaches
    recall 1.0, with a log line and a learn signal; else the clips and windows a code change must fix."""
    space = space or TUNE_SPACE

    def score(prm):
        os.environ['KIT_MEDIA_PARAMS'] = json.dumps(prm)
        TUNED.clear()
        r = bench(names, True, True)
        cr = [v['recall'] for v in r['corpus'].values() if 'recall' in v]
        return (not r['fails'], sum(cr) / max(1, len(cr)), -sum(v.get('frames', 0) for v in r['corpus'].values())), r
    best = dict(tuned())
    (bs, br), n = score(best), 1
    out = [f'tune: start: gates {"pass" if bs[0] else "fail"}, corpus recall {bs[1]:.3f}']
    for k_, vals in space.items():
        for v in vals:
            if n >= max_evals or best.get(k_, KP.get(k_)) == v:
                continue
            sc, r = score(dict(best, **{k_: v}))
            n += 1
            if sc > bs:
                best, bs, br = dict(best, **{k_: v}), sc, r
                out.append(f'tune: {k_}={v}: gates {"pass" if sc[0] else "fail"}, corpus recall {sc[1]:.3f}')
    os.environ.pop('KIT_MEDIA_PARAMS', None)
    TUNED.clear()
    ran, skip = [v for v in br['corpus'].values() if 'recall' in v], [k for k, v in br['corpus'].items() if 'skipped' in v]
    full = bs[0] and bool(ran) and not skip and all(v['recall'] >= 1 for v in ran)   # a clip not looked at proves nothing
    save_json(media_state('params.json'), {'params': best, 'active': bool(full), 'score': list(bs), 'evals': n, 'pipe': PIPE, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')})
    log('media-tune', {'evals': n, 'applied': bool(full), 'recall': round(bs[1], 3)})
    if full:
        out.append(f'APPLIED {json.dumps(best)}: {media_state("params.json")} (every corpus clip at recall 1.0, gates pass, {n} trials)')
        run([sys.executable, '-X', 'utf8', osp.join(KIT, 'kitlib', 'bossy', 'bossy.py'), 'learn', '-Skill', 'vidy', '-Kind', 'win', '-Text',   # param-ok: hang bound
             f'video.py tune applied {json.dumps(best)} after {n} trials: corpus recall 1.0'], timeout=60)
    elif bs[0] and (skip or not ran) and all(v['recall'] >= 1 for v in ran):
        out.append(f"NOT APPLIED ({n} trials, best saved inactive): {len(ran)} corpus clip(s) checked, not on this machine: {', '.join(skip) or 'all'}")
    else:
        left = {k: v['missed'] for k, v in br['corpus'].items() if v.get('missed')}
        out.append(f'NOT APPLIED ({n} trials, best saved inactive): a code change (one kitty) must fix: ' + ('; '.join(f'{k} {w}' for k, w in left.items()) or 'the synthetic gate')[:600])
    return out

def feedback(key, items_file):
    """vidy's verify phase: {states: [[t0, t1, what]], animations: [[t0, t1, max frames]], expect: [{kind, t0, t1, ...}] (expect_met),
    findings: [{kind: missed | wasted |
    wrong-label, t0, t1, frames, note}], tokens} -> labels.json next to the media, one feedback.jsonl line per finding, the clip
    in corpus.json (passed when nothing was found: nothing more happens; else open + the tune line)."""
    kd, ix = key_dir(key), ix_dir(key)
    fj = load_json(osp.join(kd, 'fetch.json'))
    if not fj or not ix:
        raise FileNotFoundError(f'no index for {key}: run pokey.py evidence index <link> first')
    j = load_json(items_file)
    if not isinstance(j, dict) or not isinstance(j.get('states'), list) or not j['states']:
        raise ValueError(f'{items_file}: {{states: [[t0, t1, what]], findings: [...]}} is required (states = every distinct screen)')
    for n, x in enumerate(j.get('expect') or [], 1):
        if not (isinstance(x, dict) and x.get('kind') and x.get('t0') is not None and x.get('t1') is not None):
            raise ValueError(f'{items_file} expect {n}: {{kind, t0, t1, [box], [minSec], [absent]}}')
    for n, st in enumerate(j['states'] + (j.get('animations') or []), 1):
        if not (isinstance(st, list) and len(st) >= 2):
            raise ValueError(f'{items_file} state {n}: [t0, t1, what] (seconds or m:ss)')
        st[0], st[1] = parse_time(st[0]), parse_time(st[1])
        if st[0] > st[1]:
            raise ValueError(f'{items_file} state {n}: t0 > t1')
    kinds, found = ('missed', 'wasted', 'wrong-label'), []
    for n, x in enumerate(j.get('findings') or [], 1):
        if not isinstance(x, dict) or x.get('kind') not in kinds or x.get('t0') is None:
            raise ValueError(f"{items_file} finding {n}: kind ({' | '.join(kinds)}) and t0 are required")
        found.append({'kind': x['kind'], 't0': round(parse_time(x['t0']), 2), 't1': round(parse_time(x.get('t1', x['t0'])), 2),
                      'frames': [str(p) for p in x.get('frames') or []], 'note': clip(str(x.get('note') or ''), 200)})
    lab = osp.join(kd, 'labels.json')
    save_json(lab, {'key': key, 'states': j['states'], 'animations': j.get('animations') or [], 'expect': j.get('expect') or [], 'pipe': PIPE, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')})
    fbf = osp.join(osp.dirname(corpus_file()), 'feedback.jsonl')
    os.makedirs(osp.dirname(fbf), exist_ok=True)
    with open(fbf, 'a', encoding='utf-8') if found else contextlib.nullcontext() as fh:
        for x in found:
            fh.write(json.dumps(dict(x, key=key, link=fj.get('link'), pipe=PIPE, at=time.strftime('%Y-%m-%dT%H:%M:%S')), ensure_ascii=False) + '\n')

    def change(cj):
        e = cj.get(key) or {}
        e.pop('media', None)
        e['added'] = time.strftime('%Y-%m-%dT%H:%M:%S')   # verified now: the newest clip, its media kept
        e.update(name=clip(str(j.get('name') or e.get('name') or osp.basename(fj.get('link') or key)), 80), link=fj.get('link'), file=fj['file'], sha=fj.get('sha'),
                 labels=lab, states=len(j['states']), pipe=PIPE, status='open' if found else 'passed', open=len(found))
        if not found:
            e['recall'] = 1.0   # perfect: the clip guards against regressions from now on
        cj[key] = e
        return e, evict(cj)
    e, gone = corpus_update(change, 'feedback')   # parallel vidys on other videos: one writer at a time
    tok, cap = int(j.get('tokens') or 0), int(CFG['vidy']['labelTokens'])
    log('media-feedback', {'key': key, 'states': len(j['states']), 'findings': len(found), 'tokenCount': tok})
    out = [f"feedback {key}: {len(j['states'])} states, {len(found)} findings ({', '.join(f'{k} {sum(1 for x in found if x['kind'] == k)}' for k in kinds if any(x['kind'] == k for x in found)) or 'none'})"
           + (f' · labelling {tok} tokens' + (f' > media.vidy.labelTokens {cap}' if tok > cap else '') if tok else '')]
    out.append(f'corpus: {key} {e["status"]} · {corpus_file()}' + (f" · media evicted: {', '.join(gone)}" if gone else ''))
    out.append('perfect: nothing more for this video' if not found else
               f'TUNE {key}: spawn kitty (kind fix): video.py bench --key {key} until recall 1.0 on it, then a full bench (no clip drops); push; then pokey.py evidence index {fj.get("link")} -Refresh and a vidy re-check of the missed windows')
    return out
