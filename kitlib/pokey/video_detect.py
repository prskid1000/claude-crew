# video_detect.py: video.py's detect stage (keyframes from pixels, coverage choice, delta pictures, sidecar actions, grabs).
# Usage: video.py runs it in its own namespace (_part('detect')): video's names are its names; never imported or run alone.
# The verb: python -X utf8 video.py detect <key> (pokey.py evidence detect). Exit codes: none (video.py's).
# Sections: L6-70 detect · L72-719 keyframes · L721-1108 choose · L1110-1278 detect stage
import kitbag   # already loaded by video.py's CFG: its _kit hidden-window default covers this part's ffmpeg spawns
# ---- detect: keyframes from pixels (block change map vs a reference frame -> episodes -> greedy coverage), sidecar actions first
KP = dict(B=16, settle=0.3, tau0=12, tau_min=5, tau_max=30, mu_min=1.5, mu_max=6, blk_px=2, cur_px=24, thin=3, anim_win=4.0, anim_hits=4,
          anim_span=2.0, anim_off=3.0, anim_gap=3.0, scroll_step=0.6, photo_frac=0.30, page_frac=0.35, toast_frac=0.08, long_ep=4.0,
          gain_min=2.0, state_cover=0.99, fill_cover=0.98, hold_min=0.2, flat_w=0.05, strong=16, anim_sample=15.0, after_cap=2.0, act_wait=0.6,
          tick_px=64, toast_max=10.0)
cv2 = np = None

def need_cv():
    """Lazily import cv2 and numpy into module globals."""
    global cv2, np
    if cv2 is None:
        import cv2 as c_, numpy as n_
        cv2, np = c_, n_

def drop(xs, x):
    """Take the entry x itself out of xs (list.remove compares entries, and those here hold arrays)."""
    xs[:] = [y for y in xs if y is not x]

def scaled_size(W, H):
    c, B = CFG['detect'], KP['B']
    s = min(1.0, float(c['edge'] if max(W, H) <= 1920 else c['edgeHi']) / max(W, H))   # never upscaled
    return max(B, int(round(W * s / B)) * B), max(B, int(round(H * s / B)) * B)

def decode(path, w, h, fps):
    """Stream scaled BGR24 numpy frames from video path at target fps via ffmpeg pipe."""
    p = subprocess.Popen([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-i', path, '-vf', f'fps={fps},scale={w}:{h}:flags=area', '-f', 'rawvideo',
                          '-pix_fmt', 'bgr24', '-'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=w * h * 12)
    n = w * h * 3
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                break
            yield np.frombuffer(b, np.uint8).reshape(h, w, 3)   # a fresh read-only buffer per frame: kept without a copy
    finally:
        p.stdout.close()
        p.wait()

def decode_at(path, w, h, t):   # one frame at t, scaled as the detector sees it
    """Yield a single scaled BGR24 frame decoded near timestamp t seconds."""
    p = subprocess.run([tool('ffmpeg') or 'ffmpeg', '-v', 'error', '-ss', f'{max(0.0, t):.2f}', '-i', path, '-frames:v', '1', '-vf', f'scale={w}:{h}:flags=area',   # param-ok: hang bound
                        '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], capture_output=True, timeout=120)
    if len(p.stdout) >= w * h * 3:
        yield np.frombuffer(p.stdout[:w * h * 3], np.uint8).reshape(h, w, 3)

class Blocks:
    """Grid helper dividing scaled w x h frames into B x B pixel blocks for change detection."""

    def __init__(s, w, h, B):
        s.B, s.bx, s.by, s.w, s.h = B, w // B, h // B, w, h
        s.iy, s.ix = np.arange(0, h + 1, B), np.arange(0, w + 1, B)

    def count(s, m):   # set pixels per block of a 0/255 mask (area mean x 256/255: +-0.5 px)
        return cv2.resize(m, (s.bx, s.by), interpolation=cv2.INTER_AREA).astype(np.float32) * (s.B * s.B / 255.0)

    def mean(s, g):   # block means from the integral image (exact, no float frame)
        I = cv2.integral(g)[np.ix_(s.iy, s.ix)].astype(np.float32)
        return (I[1:, 1:] - I[:-1, 1:] - I[1:, :-1] + I[:-1, :-1]) * (1.0 / (s.B * s.B))

    def cells(s, boxes, pad=4):   # blocks a pixel box (x0, y0, x1, y1) touches
        """Return boolean block mask covering every padded (x0, y0, x1, y1) pixel box."""
        m = np.zeros((s.by, s.bx), bool)
        for x0, y0, x1, y1 in boxes:
            m[max(0, y0 - pad) // s.B:(y1 + pad) // s.B + 1, max(0, x0 - pad) // s.B:(x1 + pad) // s.B + 1] = True
        return m

# ---- keyframes: one recording -> kept frames, events, revisits (the per-video noise model)
def keyframes(path, W, H, dur=0.0, anchors=(), params=None):
    """One recording -> {frames (kept, time order), events, revisits, cursor, ...}. Per-video noise model (max-RGB block counts +
    block means, codec pulses) -> pointer, caret and animation masks -> episodes against a reference frame K (settle, transient
    peak, scroll, fade / dim) -> candidates -> lazy greedy coverage under the budget. anchors: sidecar action times (s): the
    frame before each and the first settled frame after it are candidates, the after frame always kept."""
    need_cv()
    p = dict(KP, **tuned(), **(params or {}))
    c = CFG['detect']
    fps, B = float(p.get('fps') or c['fps']), p['B']
    S = max(2, int(round(p['settle'] * fps)))
    w, h = scaled_size(W, H)
    bl = Blocks(w, h, B)
    nb = bl.bx * bl.by
    kern, k13 = np.ones((3, 3), np.uint8), np.ones((1, 3), np.uint8)
    ksc = max(w, h) / 960.0
    cur_max, thin = p['cur_px'] * ksc, p['thin']
    tau, tau_mu, quiet_q, quiet_mu = p['tau0'], 3.0, [], []
    prev = prevg = prevmu = None
    K = None   # reference state: g, bgr, mu, cur (pointer boxes), curf (pointer found by template), t
    cands, events = [], []
    last_act = np.full((bl.by, bl.bx), -99.0, np.float32)
    anim = np.zeros((bl.by, bl.bx), bool)
    aev, tick, tk_t = [], np.zeros((bl.by, bl.bx), bool), np.full((6, bl.by, bl.bx), -99.0, np.float32)   # open animated regions; ticker mask + the last 6 activations per block
    tk_seen = np.full((bl.by, bl.bx), -99.0, np.float32)
    toasts = []   # toast tracker: a compact corner region that appears, holds, then goes
    nring = max(2, int(p['anim_win'] * fps))
    ring, rtim, ridx = np.zeros((nring, bl.by, bl.bx), bool), np.full(nring, -99.0), 0
    ring_n = np.zeros((bl.by, bl.bx), np.int16)   # activations per block inside the ring (kept incrementally)
    hann = {}
    cur = dict(pos=None, t=-9, boxes=[], box=None, v=0.0)
    cursor_path, tmpl, noise = [], dict(patch=None, n=0), dict(pulse=0.0, pulses=0, pend=None)
    ep, q, i, t_cpu, first_quiet = None, S, -1, 0.0, None
    anc = [dict(t=float(a), before=None, after=None, q=0, seen=False, fq=None) for a in sorted(anchors)]
    masks, samples = [], []   # every 0.5 s: (animated, pointer boxes, moving, ticker) + the frame (lossless PNG, encoded off the main thread)
    import concurrent.futures as cf
    pool = cf.ThreadPoolExecutor(1)
    keep_samples = not dur or dur <= 1800   # ~100 KB each: a longer video decodes them again at the end instead
    png = lambda g_: cv2.imencode('.png', g_, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1]

    def maxdiff(a, b):   # per-pixel max channel difference: a field turning red counts, not only luma
        if a.ndim == 2:
            return cv2.absdiff(a, b)
        return np.ascontiguousarray(cv2.dilate(cv2.absdiff(a, b).reshape(h, w * 3), k13)[:, 1::3])

    def sth():   # a strong luma difference: above glyph-edge contrast, 3x pair noise and the codec pulse level
        return int(max(p['strong'], 3 * tau, noise['pulse']))

    def ccs(M):   # connected components on the bounding box of the changed pixels only
        x, y, ww_, hh_ = cv2.boundingRect(cv2.findNonZero(M))
        ox, oy, ox1, oy1 = max(0, x - 2), max(0, y - 2), min(w, x + ww_ + 2), min(h, y + hh_ + 2)
        n, lab, st, cen = cv2.connectedComponentsWithStats(cv2.dilate(M[oy:oy1, ox:ox1], kern), 8)
        st = st.copy()
        st[:, 0] += ox
        st[:, 1] += oy
        return n, lab, st, cen + [ox, oy], (ox, oy, ox1, oy1)

    def comp_cells(st, ks):
        m = np.zeros((bl.by, bl.bx), bool)
        for k in ks:
            x0, y0, ww_, hh_ = st[k][:4]
            m[y0 // B:(y0 + hh_ - 1) // B + 1, x0 // B:(x0 + ww_ - 1) // B + 1] = True
        return m

    def cursor_comps(small, st, cen, g, pg, t):
        """The pointer is a small rigid patch that moves: comp j now looks like comp i did in the previous frame. Learned once
        (template), then any small comp the template matches in this or the previous frame is the pointer."""
        out, newpos = [], None
        if len(small) > 4:   # many small blobs = text or content changing, not one pointer
            return [], None
        crop = lambda img, k, ww, hh: img[int(st[k][1]):int(st[k][1]) + hh, int(st[k][0]):int(st[k][0]) + ww]
        sm = [k for k in small if st[k][2] <= cur_max and st[k][3] <= cur_max]
        for i1 in (sm if len(sm) <= 3 else []):
            for j1 in sm:
                if i1 == j1 or abs(int(st[i1][2]) - int(st[j1][2])) > 3 or abs(int(st[i1][3]) - int(st[j1][3])) > 3:
                    continue
                ww, hh = int(max(st[i1][2], st[j1][2])), int(max(st[i1][3], st[j1][3]))
                a = crop(pg, i1, ww, hh)
                xj, yj = int(st[j1][0]), int(st[j1][1])
                b = g[max(0, yj - 2):yj + hh + 2, max(0, xj - 2):xj + ww + 2]
                if a.size >= 30 and a.std() > 2 and b.shape[0] >= a.shape[0] and b.shape[1] >= a.shape[1] \
                        and float(cv2.matchTemplate(b, a, cv2.TM_CCOEFF_NORMED).max()) >= 0.5:
                    out += [i1, j1]
                    newpos = tuple(cen[j1])
                    if tmpl['n'] < 20 and len(sm) == 2:
                        tmpl['patch'] = crop(g, j1, ww, hh).copy()
                        tmpl['n'] += 1
        if tmpl['patch'] is not None:
            th, tw = tmpl['patch'].shape
            fresh = cur['pos'] is not None and t - cur['t'] <= 0.5
            for k in small:
                if k in out or fresh and math.dist(cen[k], cur['pos']) > max(80 * ksc, 3 * cur['v']):   # one pointer: a far blob is content
                    continue
                x, y, ww, hh = [int(v) for v in st[k][:4]]
                x0, y0 = max(0, x - 2), max(0, y - 2)
                for img, isnew in ((g, True), (pg, False)):
                    reg = img[y0:y + hh + 2, x0:x + ww + 2]
                    if reg.shape[0] >= th and reg.shape[1] >= tw and reg.std() > 1 and float(cv2.matchTemplate(reg, tmpl['patch'], cv2.TM_CCOEFF_NORMED).max()) >= 0.7:
                        out.append(k)
                        if isnew:
                            newpos = tuple(cen[k])
                        break
            if cur['pos'] is not None and t - cur['t'] <= 0.5:   # continuation of a fresh move
                for k in small:
                    if k not in out and 0.6 * tw <= st[k][2] <= 2.2 * tw and 0.6 * th <= st[k][3] <= 2.2 * th \
                            and math.dist(cen[k], cur['pos']) <= max(60 * ksc, 2.5 * cur['v']):
                        out.append(k)
                        newpos = tuple(cen[k])
        out = sorted(set(out))
        return (out, newpos) if len(out) <= 3 else ([], None)

    def find_cursor(g, hint=None):
        """Pointer box in one frame: the learned template, near the tracked position when known."""
        if tmpl['patch'] is None:
            return []
        th, tw = tmpl['patch'].shape
        x0 = y0 = 0
        reg = g
        if hint is not None:
            x0, y0 = max(0, int(hint[0]) - 60), max(0, int(hint[1]) - 60)
            reg = g[y0:int(hint[1]) + 60, x0:int(hint[0]) + 60]
            if reg.shape[0] < th or reg.shape[1] < tw:
                reg, x0, y0 = g, 0, 0
        _, mx, _, loc = cv2.minMaxLoc(cv2.matchTemplate(reg, tmpl['patch'], cv2.TM_CCOEFF_NORMED))
        if mx < 0.6 and hint is not None:
            return find_cursor(g)
        return [(x0 + loc[0], y0 + loc[1], x0 + loc[0] + tw, y0 + loc[1] + th)] if mx >= 0.6 else []

    def ref_diff(fb, g, mu, Kr, boxes):
        """Blocks where a frame differs from the reference (stricter: two encodings of the same pixels drift), without the
        pointer (both frames), thin carets and animated blocks -> (R, changed px)."""
        if Kr.get('curf') is None:
            Kr['curf'] = find_cursor(Kr['g'])
        bx = list(boxes or []) + find_cursor(g, cur['pos']) + Kr['curf'] + Kr['cur']
        M = cv2.threshold(maxdiff(fb, Kr['bgr']), max(tau + 4, int(1.5 * tau)), 255, cv2.THRESH_BINARY)[1]
        for x0, y0, x1, y1 in bx:
            M[max(0, y0 - 4):y1 + 4, max(0, x0 - 4):x1 + 4] = 0
        npx, badb = cv2.countNonZero(M), np.zeros((bl.by, bl.bx), bool)
        if 0 < npx < 0.05 * w * h:   # real components only: not a thin caret, and strong (glyph edges) or large (fills)
            Dg = cv2.absdiff(g, Kr['g'])
            n, lab, st, _, (ox, oy, ox1, oy1) = ccs(M)
            strong, bad = sth(), []
            for k in range(1, n):
                x0, y0, ww_, hh_, ar = [int(v) for v in st[k]]
                if ww_ <= thin + 2 and hh_ <= 48 * ksc:
                    bad.append(k)
                    continue
                sub = Dg[y0:y0 + hh_, x0:x0 + ww_][lab[y0 - oy:y0 - oy + hh_, x0 - ox:x0 - ox + ww_] == k]
                if not (sub.size and int(sub.max()) >= strong and ar >= 6) and not dim_glyph(Dg, st[k], lab, k, ox, oy):
                    bad.append(k)
            if bad:
                M[oy:oy1, ox:ox1][np.isin(lab, bad)] = 0
                npx = cv2.countNonZero(M)
                badb = comp_cells(st, bad)
        R = (bl.count(M) >= 2 * p['blk_px']) | ((np.abs(mu - Kr['mu']) >= tau_mu + (3.0 if Kr.get('pulsed') else 1.0)) & ~badb)
        R &= ~anim & ~bl.cells(bx)
        return R, npx

    def dim_glyph(Dg, s_, lab, k, ox, oy):
        """A dim glyph under heavy compression (crf 36 dark themes): edges below the strong level, but a compact text-sized
        component whose pixels clear twice the pair noise in most of its area."""
        x0, y0, ww_, hh_, ar = [int(v) for v in s_]
        if ar < 12 or ww_ < 4 or hh_ < 6 or hh_ > 64 * ksc or ww_ > 400 * ksc:
            return False
        sub = Dg[y0:y0 + hh_, x0:x0 + ww_][lab[y0 - oy:y0 - oy + hh_, x0 - ox:x0 - ox + ww_] == k]
        return sub.size > 0 and float(np.percentile(sub, 75)) >= max(10, 2 * tau)

    def red_new(a, b, R):
        if not R.any():
            return False
        red = lambda hv: ((hv[..., 0] <= 8) | (hv[..., 0] >= 172)) & (hv[..., 1] > 120) & (hv[..., 2] > 90)
        return float((red(cv2.cvtColor(a, cv2.COLOR_BGR2HSV)) & ~red(cv2.cvtColor(b, cv2.COLOR_BGR2HSV))).mean()) >= 0.0005

    def edge_blocks(a, b, thr=None):   # blocks where strong luma edges differ (text, icons) rather than a fill
        return bl.count(cv2.threshold(cv2.absdiff(a, b), thr or sth(), 255, cv2.THRESH_BINARY)[1]) >= 2 * p['blk_px']

    def modal(R, munew):
        """A panel over a dimmed page: most blocks darken by 10-70% while one compact changed box does not ('modal'); the
        reverse brightening = 'modal-closed'."""
        ok = K['mu'] > 24
        r = munew / np.maximum(K['mu'], 1.0)
        for kind, sh in (('modal', (r <= 0.9) & (r >= 0.3)), ('modal-closed', (r >= 1.1) & (r <= 3.4))):
            sh &= ok
            if sh.mean() < 0.3:
                continue
            ys, xs = np.nonzero(R & ~sh & ok)
            if len(ys):
                ba = (ys.max() - ys.min() + 1) * (xs.max() - xs.min() + 1) / nb
                inside = np.zeros_like(sh)
                inside[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True
                if 0.04 <= ba <= 0.6 and sh[~inside & ok].mean() >= 0.6:
                    return kind
        return None

    def classify(e, R, area, box, gnew, munew, curb):
        if e is None:
            return 'start'
        fr = max(1, e['frames'])
        if e['scroll'] >= max(2, 0.4 * fr):
            return 'scroll'
        if e['photo'] >= max(2, 0.4 * fr) or area >= p['page_frac'] or e['broad'] >= 0.12 and e['frames'] >= 3:   # broad and gradual: a cross-fade
            return modal(R, munew) or 'page'
        if box and area >= 0.12 and (box[2] - box[0]) * (box[3] - box[1]) >= 0.5 * nb:   # changes spread over most of the screen
            return 'page'
        if box and area <= p['toast_frac']:
            x0, y0, x1, y1 = box
            if 4 * int((edge_blocks(gnew, K['g'], max(12, 2 * tau)) & R & ~bl.cells(curb)).sum()) < int(R.sum()):
                return 'highlight'   # a fill (selection, hover, a dark theme's row tint): text unchanged
            one_line = (y1 - y0) <= 3 * max(1, round(ksc))
            corner = int(R.sum()) >= 3 and (x1 - x0) <= 0.45 * bl.bx and (x0 >= 0.55 * bl.bx or x1 <= 0.45 * bl.bx) and (y0 <= 0.2 * bl.by or y1 >= 0.8 * bl.by)
            return 'toast?' if corner else ('text' if one_line else 'change')
        return 'change'

    def cand(t, g, mu, kind, wt, why, curb, red=False, an=None, ev=None, forced=False, delta=None):
        cands.append(dict(t=t, g=g, mu=mu, kind=kind, w=wt, red=red, anim=anim.copy() if an is None else an, why=why, curb=curb, ev=ev, forced=forced, delta=delta))
        return len(cands) - 1

    def news(g1, mu1, g0, mu0):   # the blocks a state changed against the one before it (its news)
        return (edge_blocks(g1, g0, max(12, 2 * tau)) | (np.abs(mu1 - mu0) >= tau_mu + 1.0)) & ~anim

    def commit(t, fb, g, mu, R, e, why, boxes_at=()):
        nonlocal K
        ys, xs = np.nonzero(R)
        box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
        area = float(R.sum()) / nb
        curb = list(boxes_at) + find_cursor(g, cur['pos'])
        kind = classify(e, R, area, box, g, mu, curb)
        red = red_new(fb, K['bgr'], R)
        ev = dict(kind=kind, t0=round(e['t0'] if e else t, 2), t1=round(t, 2), area=round(area, 4),
                  box=[round(v * B / (w if k % 2 == 0 else h), 3) for k, v in enumerate(box)] if box else None, error=bool(red))
        events.append(ev)
        if e is not None and e.get('peak_f') is not None and e['peak_f'][0] < t - 0.5:   # a state inside the transition (a modal,
            tp, fp, gp, mp, bp = e['peak_f']                                               # a loading screen) that never held still
            ev['peak'] = cand(tp, gp, mp, 'intermediate', 1.0, 'peak', bp + find_cursor(gp), red_new(fp, K['bgr'], R), ev=len(events) - 1)
        last = e.get('last') if e else None
        ev['cand'] = cand(t, g, mu, kind, 1.0 + (1.0 if red else 0), why, curb, red, ev=len(events) - 1, delta=R & (news(g, mu, *last) if last else True))
        for c_ in cands:   # a state 'held' just before this settle is the same screen arriving: never a frame of its own
            if c_['why'] == 'held' and c_['ev'] == len(events) - 1 and c_['t'] >= t - 0.5:
                c_['w'] = 0.0
        for o in events:   # toast: an earlier small change whose region now shows its old pixels again
            if o.get('kind') == 'toast?' and t - o['t1'] <= 10 and o.get('_pre') is not None:
                x0, y0, x1, y1 = o['_pb']
                if not edge_blocks(g[y0:y1, x0:x1], o['_pre']).any():
                    o['kind'], o['shown_until'] = 'toast', round(t, 2)
                    o.pop('_pre')
        if kind == 'toast?' and box:
            x0, y0, x1, y1 = box[0] * B, box[1] * B, box[2] * B, box[3] * B
            ev['_pre'], ev['_pb'] = K['g'][y0:y1, x0:x1].copy(), (x0, y0, x1, y1)
        K = dict(g=g, bgr=fb, mu=mu, cur=list(boxes_at), t=t, curf=None)

    def anchor_step(t, fb, g, mu, active):
        for a in anc:
            if a['after'] is not None:
                continue
            if a['before'] is None:
                if t >= a['t']:
                    a['before'] = (round(t - 1 / fps, 2), prevg, prevmu)
                else:
                    continue
            a['seen'] = a['seen'] or active
            if active:
                a['q'], a['fq'] = 0, None
            elif a['seen'] or t - a['t'] >= p['act_wait']:   # wait for the screen to answer, then for it to settle
                a['q'] += 1
                a['fq'] = a['fq'] or (round(t, 2), g, mu)
                if a['q'] >= S:
                    a['after'] = a['fq']
            if a['after'] is None and t - a['t'] >= p['after_cap']:
                a['after'] = (round(t, 2), g, mu)

    def held(t, g, mu, bnow, moving):
        """A state held inside a long episode (a blank window, a spinner page, a half-loaded screen, a short hold): hold_min s of
        near-still frames (one frame is flicker), after any scroll stopped (scroll steps cover the motion; a fade's end can hold)."""
        if ep['qq'] != max(2, int(round(p['hold_min'] * fps))) or moving or t - ep.get('scroll_t', -9.0) <= p['settle']:
            return
        hot = ep['hot'] if ep.get('hot') is not None else np.zeros_like(anim)
        g0, m0 = ep.get('last') or (K['g'], K['mu'])
        if K.get('curf') is None:
            K['curf'] = find_cursor(K['g'])
        d_ = news(g, mu, g0, m0) & ~hot & ~bl.cells(list(bnow) + K['cur'] + K['curf'] + ep.get('last_cur', []))   # the pointer here and where it was
        if d_.sum() >= 2:
            cand(t, g, mu, 'state', 1.0, 'held', bnow, an=anim | hot, ev=len(events), delta=d_)
            ep['last'], ep['last_cur'] = (g, mu), list(bnow)
            for c_ in cands[-6:]:   # a progress frame just before shows this held screen half-built
                if c_['kind'] == 'progress' and t - c_['t'] <= 1.0:
                    c_['w'] = 0.0

    def anim_close(a, t_end=None):
        t1 = a['last'] if t_end is None else t_end
        x0, y0, x1, y1 = a['box']
        if t1 - a['since'] + p['anim_span'] >= 3.0 and not tick[y0:y1, x0:x1].all():   # a ticker seen before its beat was clear: no event
            events.append(dict(kind='animated', t0=round(max(0.0, a['since'] - p['anim_span']), 2), t1=round(t1, 2),
                               box=[round(x0 * B / w, 3), round(y0 * B / h, 3), round(x1 * B / w, 3), round(y1 * B / h, 3)], samples=a['samples']))

    def crop_blocks(a, b, thr):   # the B x B blocks of two block-aligned crops with >= 2 blk_px pixels apart by >= thr
        m = cv2.threshold(cv2.absdiff(a, b), thr, 255, cv2.THRESH_BINARY)[1]
        hh_, ww_ = m.shape
        return (m.reshape(hh_ // B, B, ww_ // B, B) > 0).sum(axis=(1, 3)) >= 2 * p['blk_px']

    def toast_step(t, g, mu, Aeff):
        """A toast inside any episode (a page may change under it): a compact corner panel (most of its box new pixels of another
        brightness, text among them) appears, holds >= 0.5 s, then its own pixels go at once: the old pixels or a plain background show."""
        thr = max(12, 2 * tau)
        for o in list(toasts):
            b0, b1, b2, b3 = o['b']
            inside = Aeff[b1:b3, b0:b2]
            busy = bool(inside.any())
            o['q'] = 0 if busy else o['q'] + 1
            if t - o['t0'] > p['toast_max'] + 1.0:
                drop(toasts, o)
                continue
            if o['q'] != S:
                continue
            now, pre = g[b1 * B:b3 * B, b0 * B:b2 * B], o['preg'][b1 * B:b3 * B, b0 * B:b2 * B]
            if o['on'] is None:   # settled after appearing: an opaque panel with text (icons changing or a fill alone are no toast)
                pm = cv2.absdiff(now, pre) >= thr   # its own pixels
                if crop_blocks(now, pre, thr).mean() < 0.25 or pm.mean() < 0.4 or abs(float(now[pm].mean()) - float(pre[pm].mean())) < 16:
                    drop(toasts, o)
                    continue
                o.update(on=now.copy(), pm=pm, ton=t, peak=(t, g, mu))
                continue
            off = float((cv2.absdiff(now, o['on'])[o['pm']] >= thr).mean())
            if off <= 0.25:   # still shown (what is under it may change)
                continue
            drop(toasts, o)
            t_off = t - S / fps
            if off < 0.75 or t_off - o['ton'] < 0.5 or not (float((cv2.absdiff(now, pre)[o['pm']] >= thr).mean()) <= 0.1
                                                            or float(now[o['pm']].std()) <= 0.5 * float(o['on'][o['pm']].std())):
                continue
            box = [round(b0 * B / w, 3), round(b1 * B / h, 3), round(b2 * B / w, 3), round(b3 * B / h, 3)]
            same = [e for e in events if e.get('kind') in ('toast', 'toast?') and e['t0'] <= t_off + 0.5 and e['t1'] >= o['t0'] - 0.5 and e.get('box')
                    and e['box'][0] < box[2] and box[0] < e['box'][2] and e['box'][1] < box[3] and box[1] < e['box'][3]]
            if same:   # the episode logic saw it come: this says when it went
                same[0].update(kind='toast', shown_until=round(t_off, 2))
                continue
            events.append(dict(kind='toast', t0=round(o['t0'], 2), t1=round(t_off, 2), area=round((b2 - b0) * (b3 - b1) / nb, 4), box=box, shown_until=round(t_off, 2), error=False))
            tp, gp, mp = o['peak']
            dm = np.zeros((bl.by, bl.bx), bool)
            dm[b1:b3, b0:b2] = True
            events[-1]['cand'] = cand(tp, gp, mp, 'toast', 1.0, 'toast', find_cursor(gp), ev=len(events) - 1, delta=dm)
        if not Aeff.any() or Aeff.sum() > 0.25 * nb:
            return
        nt, labt, stt, _ = cv2.connectedComponentsWithStats(cv2.dilate(Aeff.astype(np.uint8), kern), 8)
        for k in range(1, nt):
            ys_, xs_ = np.nonzero(Aeff & (labt == k))
            if not len(ys_):
                continue
            x0, y0, x1, y1 = int(xs_.min()), int(ys_.min()), int(xs_.max()) + 1, int(ys_.max()) + 1
            ww_, hh_ = x1 - x0, y1 - y0
            if len(ys_) > p['toast_frac'] * nb or ww_ > 0.45 * bl.bx or not (x0 >= 0.55 * bl.bx or x1 <= 0.45 * bl.bx) \
                    or not (y0 <= 0.2 * bl.by or y1 >= 0.8 * bl.by) or hh_ < 2 or hh_ > 0.35 * bl.by:
                continue
            o = next((o for o in toasts if o['b'][0] <= x1 and x0 <= o['b'][2] and o['b'][1] <= y1 and y0 <= o['b'][3]), None)
            if o is None:
                toasts.append(dict(b=[x0, y0, x1, y1], t0=t - 1 / fps, preg=prevg, on=None, q=0))
            elif o['on'] is None:   # still fading in: the box grows
                o['b'] = [min(o['b'][0], x0), min(o['b'][1], y0), max(o['b'][2], x1), max(o['b'][3], y1)]

    for f in decode(path, w, h, fps):
        i += 1
        t = i / fps
        c0 = time.perf_counter()
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        mu = bl.mean(g)
        if prev is None:
            K = dict(g=g, bgr=f, mu=mu, cur=[], t=0.0, curf=None)
            cand(0.0, g, mu, 'start', 1.0, 'first', [], ev=0)
            masks.append((anim.copy(), [], False, tick.copy(), False))
            if keep_samples:
                samples.append(pool.submit(png, g))
            events.append(dict(kind='start', t0=0.0, t1=0.0, cand=0))
            prev, prevg, prevmu = f, g, mu
            anchor_step(t, f, g, mu, False)
            t_cpu += time.perf_counter() - c0
            continue
        D = maxdiff(f, prev)
        if cv2.countNonZero(cv2.threshold(D, 40, 255, cv2.THRESH_BINARY)[1]) < 0.0002 * w * h:   # quiet pair: codec noise only
            if i % 3 == 0:
                cdf = np.cumsum(cv2.calcHist([D], [0], None, [256], [0, 256]).ravel()) / D.size
                quiet_q.append(int(np.searchsorted(cdf, 0.9995)))
                quiet_mu.append(float(np.percentile(np.abs(mu - prevmu), 99.5)))
                del quiet_q[:-60], quiet_mu[:-60]
                if len(quiet_q) >= 5:
                    tau = int(np.clip(np.median(quiet_q) + 3, p['tau_min'], p['tau_max']))
                    tau_mu = float(np.clip(np.median(quiet_mu) + 1.0, p['mu_min'], p['mu_max']))
        M = cv2.threshold(D, tau, 255, cv2.THRESH_BINARY)[1]
        Araw = bl.count(M) >= p['blk_px']   # before the pointer, caret and ticker drops: a ticker's thin digits count
        if tick.any():
            M[cv2.resize(tick.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0] = 0
        npx = cv2.countNonZero(M)
        dropb = None
        if 0 < npx < 0.01 * w * h:   # small changes: pointer and caret separation
            n, lab, st, cen, (ox, oy, ox1, oy1) = ccs(M)
            thin_k = [k for k in range(1, n) if st[k][2] <= thin + 2 and st[k][3] <= 48 * ksc]
            small = [k for k in range(1, n) if k not in thin_k and st[k][2] <= 2 * cur_max and st[k][3] <= 2 * cur_max]
            curk, newpos = cursor_comps(small, st, cen, g, prevg, t)
            if curk:
                pos = newpos if newpos is not None else tuple(cen[curk[-1]])
                kn = min(curk, key=lambda k: math.dist(cen[k], pos))
                cur['v'] = math.dist(pos, cur['pos']) if cur['pos'] is not None and t - cur['t'] <= 0.25 else 0.0
                cur.update(pos=pos, t=t, boxes=[(int(st[k][0]), int(st[k][1]), int(st[k][0] + st[k][2]), int(st[k][1] + st[k][3])) for k in curk],
                           box=(int(st[kn][0]), int(st[kn][1]), int(st[kn][0] + st[kn][2]), int(st[kn][1] + st[kn][3])))
                cursor_path.append((round(t, 2), round(pos[0] / w, 3), round(pos[1] / h, 3)))
            drop = thin_k + curk
            if drop:
                M[oy:oy1, ox:ox1][np.isin(lab, drop)] = 0
                dropb = comp_cells(st, drop)
        dmu = np.abs(mu - prevmu)
        A = (bl.count(M) >= p['blk_px']) | ((dmu >= tau_mu) & (True if dropb is None else ~dropb))
        # codec pulse (a keyframe re-quantises the whole picture): broad, weak, no mean shift, isolated in time
        if noise['pend'] is not None:   # confirm the previous candidate: the next pair is calm again
            if A.mean() < 0.02:
                noise['pulse'] = min(48.0, max(noise['pulse'], noise['pend']))
                noise['pulses'] += 1
                K['pulsed'] = True   # a re-quantised picture shifts block means a little: the reference needs a larger shift
                if ep is None:   # re-anchor the reference, except blocks whose mean moved (a real change riding on the pulse)
                    keep = np.abs(prevmu - K['mu']) >= tau_mu + 1.0
                    km = cv2.resize(keep.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
                    g2, f2, m2 = prevg.copy(), prev.copy(), prevmu.copy()
                    g2[km], f2[km], m2[keep] = K['g'][km], K['bgr'][km], K['mu'][keep]
                    K.update(g=g2, bgr=f2, mu=m2, curf=None, pulsed=False)
            noise['pend'] = None
        elif ep is None and q >= S and A.mean() >= 0.08 and float(np.median(dmu[A])) < 1.0:
            if cv2.countNonZero(cv2.threshold(D, max(24, 3 * tau), 255, cv2.THRESH_BINARY)[1]) < 0.15 * max(1, npx):
                noise['pend'] = float(np.percentile(cv2.absdiff(g, prevg)[M > 0], 97)) + 4 if npx else 0.0
                A = np.zeros_like(A)
        # motion on the changed region (before the animation update: a scroll or a fade is no animation)
        Aeff0 = A & ~anim
        area0 = float(Aeff0.sum()) / nb
        is_scroll = is_photo = photo_dim = False
        scroll_info = None
        if area0 >= 0.06:
            ys3, xs3 = np.nonzero(Aeff0)
            y0, y1, x0, x1 = ys3.min() * B, (ys3.max() + 1) * B, xs3.min() * B, (xs3.max() + 1) * B
            if y1 - y0 >= 64 and x1 - x0 >= 64:
                ds = 2 if (y1 - y0) * (x1 - x0) > 200000 else 1   # phase correlation at half size on big regions
                a2, b2 = prevg[y0:y1, x0:x1], g[y0:y1, x0:x1]
                if ds > 1:
                    a2, b2 = cv2.resize(a2, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA), cv2.resize(b2, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
                if a2.shape not in hann:
                    hann[a2.shape] = cv2.createHanningWindow((a2.shape[1], a2.shape[0]), cv2.CV_32F)
                (sx, sy), resp = cv2.phaseCorrelate(a2.astype(np.float32), b2.astype(np.float32), hann[a2.shape])
                sx, sy, hh, ww = sx * ds, sy * ds, y1 - y0, x1 - x0
                if resp >= 0.08 and (abs(sy) >= 1 or abs(sx) >= 1) and (abs(sx) < 1.5 or abs(sy) < 1.5) and abs(sy) < hh / 2 and abs(sx) < ww / 2:
                    # a rigid shift, checked on a low-pass copy (sub-pixel text aliasing fails a raw-pixel test)
                    ab, bb = cv2.GaussianBlur(a2, (0, 0), 1.5), cv2.GaussianBlur(b2, (0, 0), 1.5)
                    aw = cv2.warpAffine(ab, np.float32([[1, 0, sx / ds], [0, 1, sy / ds]]), (ab.shape[1], ab.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                    my, mx = int(abs(sy / ds)) + 2, int(abs(sx / ds)) + 2
                    r0 = float(cv2.absdiff(ab, bb)[my:-my, mx:-mx].mean())
                    r1 = float(cv2.absdiff(aw, bb)[my:-my, mx:-mx].mean())
                    if r0 >= 1.0 and r1 <= 0.25 * r0:
                        is_scroll, scroll_info = True, (abs(sy) + abs(sx), hh if abs(sy) >= abs(sx) else ww)
        if area0 >= p['photo_frac'] and not is_scroll:   # a global gain / offset on block means: a fade, or the dim behind a modal
            x_, y_ = prevmu.ravel(), mu.ravel()
            (ga, gc), *_ = np.linalg.lstsq(np.vstack([x_, np.ones_like(x_)]).T, y_, rcond=None)
            res = np.abs(y_ - (ga * x_ + gc))
            expl = res <= max(2.0, 3 * 1.4826 * float(np.median(res)))
            if expl.mean() >= 0.5 and (abs(ga - 1) >= 0.02 or abs(gc) >= 2):
                is_photo, photo_dim = True, ga < 0.98 and expl.mean() < 0.97
        # a ticker (a small clock or counter stepping at a steady beat): masked like the pointer, never an event or a state
        hit = Araw & (t - tk_t[-1] >= 0.25) if Araw.mean() <= 0.05 else None   # a broad change hides a tick: a skipped beat is fine
        if hit is not None and hit.any():
            tk_t[:-1, hit] = tk_t[1:, hit]
            tk_t[-1, hit] = t
            d = np.diff(tk_t[:, hit], axis=0)
            dm_ = np.median(d, axis=0)
            r_ = d / np.maximum(dm_, 1e-3)
            beat = np.zeros_like(tick)   # >= 4 of 5 gaps one steady beat (one stray blip allowed), beat 0.8-2.5 s (a caret blinks faster)
            beat[hit] = (dm_ >= 0.8) & (dm_ <= 2.5) & ((np.abs(r_ - 1.0) <= 0.15).sum(axis=0) >= 4)
            if beat.any():
                n_tick = int(tick.sum())
                nk, labk, stk, _ = cv2.connectedComponentsWithStats((beat | tick).astype(np.uint8), 8)
                for k in range(1, nk):
                    if stk[k][2] * B <= p['tick_px'] * ksc and stk[k][3] * B <= p['tick_px'] * ksc:
                        nw = (labk == k) & beat & ~tick
                        tick |= nw
                        for m_ in masks[max(0, int(float(tk_t[:, nw][tk_t[:, nw] > 0].min(initial=t)) * 2)):] if nw.any() else []:   # it ticked from its first beat on
                            m_[0][nw] = m_[3][nw] = True
                if tick.sum() > n_tick:   # changes settled before the beat was clear, inside the ticker only: no frame, no event
                    ys_, xs_ = np.nonzero(tick)
                    tb = ((xs_.min() - 1) * B / w, (ys_.min() - 1) * B / h, (xs_.max() + 2) * B / w, (ys_.max() + 2) * B / h)
                    for e_ in events:
                        b_ = e_.get('box')
                        if e_['kind'] in ('text', 'change', 'toast?') and b_ and tb[0] <= b_[0] and tb[1] <= b_[1] and b_[2] <= tb[2] and b_[3] <= tb[3]:
                            e_['kind'] = 'ticker'
                            if e_.get('cand') is not None:
                                cands[e_['cand']]['w'] = 0.0
        last_act[A] = t
        tk_seen[Araw] = t
        tick &= ~(t - tk_seen > p['anim_off'])   # gone quiet (a broad change hides its beat, not its activity)
        A &= ~tick
        # animation: a block active >= anim_hits times spread over >= anim_span s within the last anim_win s
        motion_ep = ep is not None and (ep['scroll'] + ep['photo']) >= 0.5 * max(1, ep['frames'])
        slot = ridx % nring
        ring_n -= ring[slot]
        ring[slot] = A if not (is_scroll or is_photo or motion_ep) else False
        ring_n += ring[slot]
        rtim[slot] = t
        ridx += 1
        hot = ring_n >= p['anim_hits']
        if hot.any():
            sub, tt = ring[:, hot], rtim[:, None]
            was = anim.copy()
            anim[hot] |= (np.where(sub, tt, -np.inf).max(axis=0) - np.where(sub, tt, np.inf).min(axis=0)) >= p['anim_span']
            if (anim & ~was).any():   # it moved since anim_win s ago: the coverage fill's earlier samples ignore it too
                for m_ in masks[max(0, int((t - p['anim_win']) * 2)):]:
                    m_[0][anim & ~was] = True
        if anim.any():   # blocks leave the animated set after anim_off s without activity
            anim &= ~(t - last_act > p['anim_off'])
        anim |= tick
        if anim.any():   # one animated event per connected region (a ticker aside)
            na, laba, sta, _ = cv2.connectedComponentsWithStats(cv2.dilate((anim & ~tick).astype(np.uint8), kern), 8)
            regs = []
            for k in range(1, na):
                mk = (laba == k) & anim & ~tick
                if not mk.any():
                    continue
                ys2, xs2 = np.nonzero(mk)
                regs.append((mk, [int(xs2.min()), int(ys2.min()), int(xs2.max()) + 1, int(ys2.max()) + 1], float(last_act[mk].max())))
            for a in aev:
                a['cur'] &= anim   # its blocks that still move: a quiet event never captures a later region
                a['near'] = cv2.dilate(a['cur'].astype(np.uint8), kern) > 0
            for mk, bx_, la in regs:   # matched by the blocks each region holds now (union boxes would snowball into one)
                own = [a for a in aev if (a['near'] & mk).any()]
                if not own:
                    aev.append(dict(box=bx_, since=t, last=la, samples=[], cur=mk, near=mk, seen=t))
                    continue
                a0 = own[0]
                a0['cur'] = (a0['cur'] | mk) if a0.get('seen') == t else mk
                a0['seen'] = t
                for a in own[1:]:   # one region now spans two events: they are one
                    a0['cur'] |= a['cur']
                    a0['since'], a0['samples'] = min(a0['since'], a['since']), sorted(set(a0['samples'] + a['samples']))
                    a0['box'] = [min(a0['box'][0], a['box'][0]), min(a0['box'][1], a['box'][1]), max(a0['box'][2], a['box'][2]), max(a0['box'][3], a['box'][3])]
                    drop(aev, a)
                a0['box'] = [min(a0['box'][0], bx_[0]), min(a0['box'][1], bx_[1]), max(a0['box'][2], bx_[2]), max(a0['box'][3], bx_[3])]
                a0['last'] = max(a0['last'], la)
        for a in [a for a in aev if t - a['last'] >= p['anim_gap']]:   # one animated event per region; gaps < anim_gap s bridged
            anim_close(a)
            drop(aev, a)
        Aeff = A & ~anim
        if not (is_scroll or is_photo):
            toast_step(t, g, mu, Aeff)
        active = bool(Aeff.any())
        if active:
            if ep is None:
                ep = dict(t0=t - 1 / fps, peak=-1e9, peak_f=None, scroll=0, scroll_acc=0.0, photo=0, photo_dim=0, frames=0, last_force=t, broad=0.0)
            ep['frames'] += 1
            ep['broad'] = max(ep['broad'], area0) if not is_scroll else ep['broad']
            q, first_quiet = 0, None
            if is_scroll:
                ep['scroll'] += 1
                ep['scroll_t'] = t
                ep['scroll_acc'] += scroll_info[0]
                if ep['scroll_acc'] >= p['scroll_step'] * scroll_info[1]:   # a frame per 0.6 viewport: every line fully seen once
                    ep['scroll_acc'] = 0.0
                    cand(t, g, mu, 'scroll', 1.0, 'scroll-step', find_cursor(g, cur['pos']), ev=len(events))
            if is_photo:
                ep['photo'] += 1
                ep['photo_dim'] += int(photo_dim)
            # transient peak: most different from the reference, least moving
            bnow = (cur['boxes'] if cur['t'] == t else []) + ([cur['box']] if cur['box'] else [])
            asum = float(Aeff.sum())
            if not (is_scroll or is_photo) and asum <= 0.02 * nb:   # near-still frames only
                Rc = edge_blocks(g, K['g']) & ~anim & ~bl.cells(bnow)
                rs = float(Rc.sum())
                if rs > 0 and rs - 2.0 * asum > ep['peak']:
                    ep['peak'], ep['peak_f'] = rs - 2.0 * asum, (t, f, g, mu, list(bnow))
            # a state held inside a long episode (a blank window, a spinner page, a half-loaded screen): only a little still moves
            ep['qq'], ep['hot'] = (ep.get('qq', 0) + 1, Aeff | (ep['hot'] if ep.get('hot') is not None else Aeff)) if asum <= 0.01 * nb else (0, None)
            held(t, g, mu, bnow, is_scroll or is_photo)
            if t - ep['last_force'] >= p['long_ep'] and ep['peak_f'] is not None:   # no settle for long_ep s: a progress frame
                tp, fp, gp, mp, bp = ep['peak_f']
                cand(tp, gp, mp, 'progress', 0.7, 'long-episode', bp, ev=len(events))
                ep['last_force'], ep['peak'] = t, -1e9
        else:
            q += 1
            if q == 1:
                first_quiet = (t, f, g, mu, (list(cur['boxes']) if cur['t'] == t else []) + ([cur['box']] if cur['box'] else []))
            if ep is not None and q < S:   # a near-still run that ends quiet but too short to settle still holds a state
                ep['qq'] = ep.get('qq', 0) + 1
                held(t, g, mu, (list(cur['boxes']) if cur['t'] == t else []) + ([cur['box']] if cur['box'] else []), False)
            if q == S and ep is not None:
                tq, fq, gq, mq, cq = first_quiet
                R, rpx = ref_diff(fq, gq, mq, K, cq)
                moved = R.sum() >= 1 and (rpx >= 12 or R.sum() >= 2)
                if moved:
                    commit(tq, fq, gq, mq, R, ep, 'settled', cq)
                else:   # same state: re-anchor the reference so codec drift never accumulates
                    K.update(g=gq, bgr=fq, mu=mq, curf=None, cur=list(cq))
                    if ep['peak_f'] is not None and ep['frames'] >= 2 and ep['photo'] < max(2, 0.4 * ep['frames']):
                        tp, fp, gp, mp, bp = ep['peak_f']
                        Rp, _ = ref_diff(fp, gp, mp, K, bp)
                        if Rp.sum() >= 2:
                            red = red_new(fp, K['bgr'], Rp)
                            events.append(dict(kind='transient', t0=round(ep['t0'], 2), t1=round(t, 2), error=bool(red)))
                            events[-1]['cand'] = cand(tp, gp, mp, 'transient', 1.2, 'reverted', bp + find_cursor(gp), red, ev=len(events) - 1, delta=Rp)
                ep = None
        due = [a for a in aev if not a['samples'] or t - a['samples'][-1] >= p['anim_sample']]   # one sample per anim_sample s
        for a in due:
            a['samples'].append(round(t, 2))
        if any(len(a['samples']) > 1 for a in due):
            cand(t, g, mu, 'anim-sample', 0.5, 'animated', find_cursor(g, cur['pos']), an=np.zeros_like(anim))
        anchor_step(t, f, g, mu, active)
        if int(t * 2 + 1e-6) > len(masks) - 1:   # the animation mask and the pointer every 0.5 s: the coverage fill ignores them
            masks.append((anim.copy(), (list(cur['boxes']) if cur['t'] == t else []) + ([cur['box']] if cur['box'] else []), is_scroll or is_photo or motion_ep, tick.copy(), active))
            if keep_samples:
                samples.append(pool.submit(png, g))
        prev, prevg, prevmu = f, g, mu
        t_cpu += time.perf_counter() - c0
    if prev is None:
        return None
    if ep is not None:   # still open at the end, quiet or not
        R, _ = ref_diff(prev, prevg, prevmu, K, None)
        if R.sum() >= 1:
            commit(i / fps, prev, prevg, prevmu, R, ep, 'end', [cur['box']] if cur['box'] else [])
    for a in aev:
        anim_close(a, i / fps)
    for a in anc:   # a sidecar action: the frame before (a candidate) and the settled frame after (always kept)
        if a['before'] is None:
            continue
        ta, ga_, ma = a['after'] or (round(i / fps, 2), prevg, prevmu)
        a['bc'] = cand(a['before'][0], a['before'][1], a['before'][2], 'before', 1.0, 'action', [], an=np.zeros_like(anim))
        a['ac'] = cand(ta, ga_, ma, 'action', 1.0, 'action', [], an=np.zeros_like(anim), forced=True)
    for e in events:
        if e.get('kind') == 'toast?':
            e['kind'] = 'text' if e.get('box') and e['box'][3] - e['box'][1] <= 3 * B / h * max(1, round(ksc)) + 1e-6 else 'change'
        e.pop('_pre', None)
        e.pop('_pb', None)
    c1 = time.perf_counter()
    budget = int(min(float(c['maxFrames']), float(c['frames']) + float(c['framesPerMin']) * (dur or (i + 1) / fps) / 60.0))

    def resample():   # the 0.5 s samples kept during the pass (no second decode), decoded a few ahead
        q_ = [pool.submit(lambda fu: cv2.imdecode(fu.result(), cv2.IMREAD_GRAYSCALE), fu) for fu in samples[:4]]
        for n in range(len(samples)):
            if n + 4 < len(samples):
                q_.append(pool.submit(lambda fu: cv2.imdecode(fu.result(), cv2.IMREAD_GRAYSCALE), samples[n + 4]))
            yield n / 2.0, q_[n].result()
            q_[n] = None
    try:
        sel = choose(cands, bl, tau, tau_mu, dict(p, pulse=noise['pulse'], native=(W, H), segs=segments_of(dur or (i + 1) / fps)), budget, resample if len(samples) == len(masks) else
                     lambda: ((n / 2.0, cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)) for n, fr in enumerate(decode(path, w, h, 2))), masks)
    finally:
        pool.shutdown()
    t_sel = time.perf_counter() - c1
    return dict(size=[W, H], analysis=[w, h], fps=fps, frames_analysed=i + 1, tau=tau, tau_mu=round(tau_mu, 2), pulse=round(noise['pulse'], 1),
                budget=budget, cands=cands, kept=sel['kept'], revisits=sel['revisits'], cover=sel['cover'], fills=sel['fills'], shown=sel['shown'], images=sel['images'], events=events, anchors=anc, masks=masks,
                cursor=cursor_path, ms_per_frame=round(1000 * (t_cpu + t_sel) / max(1, i + 1), 2), ms_select=round(1000 * t_sel))

# ---- choose: greedy coverage, image tokens, delta pictures, fills, sidecar actions
def choose(cands, bl, tau, tau_mu, p, budget, resample=None, masks=()):
    """Lazy greedy coverage: a block of a candidate is covered when a kept frame shows the same pixels there (directly or after a
    scroll shift); gain = weight x uncovered block value (edges = content, 3x; flat fills, the pointer and animation ~0)."""
    B = bl.B
    def value(c):   # block value: content = edges (text, icons) up to 3; a flat fill, the pointer and animation ~0
        gx, gy = cv2.Sobel(c['g'], cv2.CV_16S, 1, 0), cv2.Sobel(c['g'], cv2.CV_16S, 0, 1)
        e = bl.mean(cv2.addWeighted(cv2.convertScaleAbs(gx), 0.5, cv2.convertScaleAbs(gy), 0.5, 0))
        en = max(6.0, 0.5 * float(np.percentile(e[e > 2], 90)) if (e > 2).any() else 6.0)
        u = np.maximum(p['flat_w'], 3.0 * np.minimum(1.0, e / en))
        u[c['anim']] = 0.0
        u[bl.cells(c.get('curb') or [])] = 0.0
        c.update(u=u, cov=np.zeros_like(u, bool), upto=0)
    for c in cands:
        value(c)
    tcov = max(p['strong'], 2 * tau + 6, p.get('pulse', 0))
    memo = {}

    def lags(a, b, n):   # the n best shifts m of b against a (b[y] = a[y - m]) by normalised cross-correlation
        a, b, L = a - a.mean(), b - b.mean(), len(a)
        nf = 1 << (2 * L).bit_length()
        r = np.fft.irfft(np.conj(np.fft.rfft(a, nf)) * np.fft.rfft(b, nf), nf)
        r, lag = np.concatenate([r[nf - L + 1:], r[:L]]), np.arange(-L + 1, L)
        r[(lag == 0) | (np.abs(lag) >= L // 2)] = -np.inf
        top = np.argsort(-r)[:n]
        nr = math.sqrt(float((a * a).sum() * (b * b).sum())) or 1.0
        return [int(lag[j]) for j in top if r[j] / nr >= 0.5]

    def covered(c, k, keep=True, shift=True):   # shift False: in place only (a delta pastes crops on its base unscrolled)
        key = (id(c), id(k))
        if keep and key in memo:
            return memo[key]
        cov = np.abs(c['mu'] - k['mu']) < tau_mu + 1.0   # same block means first: the pixel test only where they hold
        if cov.any():
            cov &= bl.count(cv2.threshold(cv2.absdiff(c['g'], k['g']), tcov, 255, cv2.THRESH_BINARY)[1]) < p['blk_px']
        if shift and cov.mean() < 0.5 and abs(c['t'] - k['t']) <= 30:   # the same content scrolled (nearby in time): shifts from row / column profiles
            ys, xs = np.nonzero(~cov)
            y0, y1, x0, x1 = ys.min() * B, (ys.max() + 1) * B, xs.min() * B, (xs.max() + 1) * B
            a_, b_ = k['g'][y0:y1, x0:x1].astype(np.float32), c['g'][y0:y1, x0:x1].astype(np.float32)
            hh, ww = c['g'].shape
            for dy, dx in [(m, 0) for m in lags(a_.mean(1), b_.mean(1), 2)] + [(0, m) for m in lags(a_.mean(0), b_.mean(0), 1)]:
                d2 = cv2.absdiff(c['g'], np.roll(k['g'], (dy, dx), (0, 1)))
                if dy > 0:
                    d2[:dy] = 255
                if dy < 0:
                    d2[dy:] = 255
                if dx > 0:
                    d2[:, :dx] = 255
                if dx < 0:
                    d2[:, dx:] = 255
                cov |= bl.count(cv2.threshold(d2, tcov, 255, cv2.THRESH_BINARY)[1]) < p['blk_px']
        if keep:
            memo[key] = cov
        return cov

    def gain(c):
        while c['upto'] < len(kept):
            c['cov'] |= covered(c, kept[c['upto']])
            c['upto'] += 1
        return c['w'] * float(c['u'][~c['cov']].sum())

    import heapq
    first = cands[0]
    first['gain'] = float(first['u'].sum())
    kept = [first]
    for c in sorted((c for c in cands[1:] if c['forced']), key=lambda c: c['t']):   # sidecar actions: kept unless a kept frame shows them
        if len(kept) < budget and gain(c) >= p['gain_min']:
            c['gain'] = gain(c)
            kept.append(c)
    rest = [c for c in cands[1:] if not any(c is k for k in kept)]
    heap = [(-float('inf'), j) for j in range(len(rest))]
    heapq.heapify(heap)
    while heap and len(kept) < budget:
        _, j = heapq.heappop(heap)
        c = rest[j]
        gnow = gain(c)
        if heap and gnow < -heap[0][0] - 1e-9:
            if gnow >= p['gain_min']:   # gains only shrink: one under the floor never comes back
                heapq.heappush(heap, (-gnow, j))
            continue
        if gnow < p['gain_min']:
            break
        c['gain'] = gnow
        kept.append(c)
    # every distinct state shown whole by ONE kept frame (a reader cannot merge two frames): the rest of the budget goes to the
    # states that no single kept frame covers to state_cover, the least covered first
    def single(c):   # the best share of the state's news (else its whole content) that one kept frame shows
        d = c['delta'] if c.get('delta') is not None and c['delta'].any() else np.ones_like(c['u'], bool)
        tot = float(c['u'][d].sum()) or 1.0
        return max((float(c['u'][d & covered(c, k)].sum()) / tot for k in sorted(kept, key=lambda k: abs(k['t'] - c['t']))[:8]), default=0.0)
    states = [c for c in cands if c['w'] > 0 and c['kind'] not in ('scroll', 'anim-sample', 'progress') and not any(c is k for k in kept)]
    while states and len(kept) < budget:
        sc = [(single(c), c) for c in states]
        v, c = min(sc, key=lambda x: x[0])
        if v >= p['state_cover']:
            break
        c['gain'] = (1 - v) * float(c['u'].sum())
        kept.append(c)
        states = [x for v_, x in sc if x is not c and v_ < p['state_cover']]
    held_ = [c for c in cands if c['w'] > 0 and c['kind'] not in ('scroll', 'anim-sample', 'progress', 'intermediate')]
    fills = fill(kept, resample, masks, value, covered, p, tau_mu + 1.0, held_) if resample else []
    kept.sort(key=lambda c: c['t'])
    kept[:] = [k for n, k in enumerate(kept) if n == 0 or k['t'] - kept[n - 1]['t'] >= 0.05]   # two picks at one time = one image twice
    def seen(c, k):   # the blocks of c that kept frame k's picture shows: a delta = its base outside the crops, itself inside
        d = k.get('dl')
        if d is None:
            return covered(c, k)
        return (covered(c, k, False, False) & d['M']) | (covered(c, d['base'], False, False) & ~d['M'])
    need, force = max(p['fill_cover'], float(CFG['detect']['fillCoverage'])), set()
    for _ in range(4):   # a state a whole kept frame showed (a scroll shift too) that its delta picture no longer shows: that frame stays whole
        images, back = deltas(kept, covered, bl, p, tau_mu + 1.0, force), set()
        for c in held_:
            tot = float(c['u'].sum())
            if tot <= 0 or any(c is k for k in kept):
                continue
            near = sorted(kept, key=lambda k: abs(k['t'] - c['t']))[:6]
            sh = [(float(c['u'][covered(c, k)].sum()) / tot, k) for k in near]
            v, k = max(sh, key=lambda x: x[0])
            if v >= need and k.get('dl') and max(float(c['u'][seen(c, k_)].sum()) / tot for k_ in near) < need:
                back.add(id(k))
        if not back:
            break
        force |= back
    ids = {id(k): n for n, k in enumerate(kept)}

    def cover(c):   # the kept frame that shows this candidate's screen (itself, else the best earlier match), or None
        if id(c) in ids:
            return ids[id(c)], 1.0
        if c.get('same') is not None:
            return c['same'], 1.0
        best = (None, 0.0)
        for n, k in sorted(enumerate(kept), key=lambda x: abs(x[1]['t'] - c['t']))[:6]:
            v = float(seen(c, k).mean())
            if v > best[1]:
                best = (n, v)
        return best
    revisits, kmu, kt = [], np.stack([k['mu'] for k in kept]), np.array([k['t'] for k in kept])
    for c in rest:   # an unselected state a kept earlier frame shows whole: "same as kNNN"
        if id(c) in ids or c['kind'] in ('scroll', 'anim-sample', 'progress'):
            continue
        maybe = ((np.abs(kmu - c['mu'][None]) < tau_mu + 1.0).mean(axis=(1, 2)) >= 0.995) & (kt < c['t'] - 0.5)   # block means first: pixels only for those
        for n in (int(x) for x in np.nonzero(maybe)[0]):
            k = kept[n]
            if seen(c, k).mean() >= 0.995:
                c['same'] = n
                revisits.append(dict(t=round(c['t'], 2), same_as=n))
                break
    def shown(t, g):   # the best share of a frame's content one kept frame shows (the pointer and animation aside)
        c = dict(t=t, g=g, mu=bl.mean(g), anim=masks[min(len(masks) - 1, int(t * 2))][0] if masks else np.zeros((bl.by, bl.bx), bool), curb=[])
        value(c)
        tot = float(c['u'].sum()) or 1.0
        return max(float(c['u'][seen(c, k) if k.get('dl') else covered(c, k, False)].sum()) / tot for k in kept)
    return dict(kept=kept, revisits=revisits, cover=cover, fills=fills, shown=shown, images=images)

def claude_tokens(w, h):
    """Claude's image cost: one token per 28 x 28 patch (padded up) after its resize to a long edge <= 1568 px and <= 1568 patches."""
    s = min(1.0, 1568 / max(w, h))
    while math.ceil(w * s / 28) * math.ceil(h * s / 28) > 1568:
        s *= 0.99
    return math.ceil(w * s / 28) * math.ceil(h * s / 28)

def vidy_size(W, H):   # a full frame as vidy gets it: native, long edge <= VIDY_EDGE
    s = min(1.0, VIDY_EDGE / max(W, H))
    return int(W * s), int(H * s)

TILE_LABEL, TILE_MIN = 28, 224   # a montage tile: the label strip on top (one patch row); its least width (the label `k012 12:34 @1234,567` fits)

def deltas(kept, covered, bl, p, mu_tol, force=()):
    """Each kept frame's cheapest picture that still shows all of it (no model): the full frame, or a DELTA = a full kept frame
    (its base) + native crops of the blocks that differ from it in place (merged boxes + detect.deltaMarginPx, on the 28 px patch
    grid) when they cost <= detect.deltaShare of a full frame; no crop = the same as its base, no image. Deltas in a row on one
    base within detect.montageSec share one montage (time-labelled tiles, <= 1568 px and 1568 patches: never resized). A base is
    in the delta's vidy segment (a segment vidy reads only its own); force: ids of frames kept whole.
    Returns the images [{kind full | montage, frames: [kept index], tiles: [(n, box, (x, y, scale))], size, tokens}]."""
    c = CFG['detect']
    W, H = p['native']
    full, share, B = claude_tokens(*vidy_size(W, H)), float(c['deltaShare']), bl.B
    sx, sy, mg = W / bl.w, H / bl.h, int(c['deltaMarginPx'])
    kern = np.ones((3, 3), np.uint8)

    def tile(b):   # a crop's tile size (label strip on top, padded to the patch grid) and the scale it needs to fit 1568 px
        s = min(1.0, 1568 / (b[2] - b[0]))   # >= 0.82 on a 1920 px frame: sharper than the full frame Claude shrinks to 1456 px
        return min(1568, max(TILE_MIN, 28 * math.ceil(round((b[2] - b[0]) * s, 6) / 28))), 28 * math.ceil(round((b[3] - b[1]) * s, 6) / 28) + TILE_LABEL, s

    def cost(bs):
        return sum(tile(b)[0] * tile(b)[1] // 784 for b in bs)

    def boxes_of(U):   # changed blocks -> native crop boxes; two boxes merge when the union costs no more than both
        n, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(U.astype(np.uint8), kern), 8)
        bs = []
        for x0, y0, ww, hh, _a in st[1:]:
            bs.append([max(0, int(x0 * B * sx) - mg), max(0, int(y0 * B * sy) - mg), min(W, int((x0 + ww) * B * sx) + mg), min(H, int((y0 + hh) * B * sy) + mg)])
        merged = True
        while merged and len(bs) > 1:
            merged = False
            for i in range(len(bs)):
                for j in range(i + 1, len(bs)):
                    u = [min(bs[i][0], bs[j][0]), min(bs[i][1], bs[j][1]), max(bs[i][2], bs[j][2]), max(bs[i][3], bs[j][3])]
                    if cost([u]) <= cost([bs[i], bs[j]]):
                        bs[i], merged = u, True
                        del bs[j]
                        break
                if merged:
                    break
        return sorted(bs, key=lambda b: (b[1], b[0]))

    def mask_of(bs):   # the blocks a crop holds whole (border blocks stay the base's: conservative)
        m = np.zeros((bl.by, bl.bx), bool)
        for x0, y0, x1, y1 in bs:
            m[math.ceil(y0 / sy / B):int(y1 / sy // B), math.ceil(x0 / sx / B):int(x1 / sx // B)] = True
        return m
    segs = p.get('segs') or [(0.0, 1e9)]
    seg = lambda t: next((i for i, (a, b) in enumerate(segs) if a <= t < b), len(segs) - 1)
    fulls = []
    for n, k in enumerate(kept):
        k.pop('dl', None)
        best, mine = None, [f for f in fulls if seg(f['t']) == seg(k['t'])]
        if n and share > 0 and mine and id(k) not in force:
            bound = (np.abs(np.stack([f['mu'] for f in mine]) - k['mu'][None]) < mu_tol).mean(axis=(1, 2))
            near = sorted(range(len(mine)), key=lambda j: abs(mine[j]['t'] - k['t']))[:3]
            for j in dict.fromkeys([int(x) for x in np.argsort(-bound)[:3]] + near):
                U = ~covered(k, mine[j], False, False) & (k['u'] > 0)
                bs = boxes_of(U) if U.any() else []
                if best is None or cost(bs) < best[0]:
                    best = (cost(bs), mine[j], bs)
        if best is not None and best[0] <= share * full:
            k['dl'] = dict(base=best[1], boxes=best[2], M=mask_of(best[2]))
        else:
            fulls.append(k)
    ix = {id(k): n for n, k in enumerate(kept)}
    images, cur = [], None
    for n, k in enumerate(kept):
        d = k.get('dl')
        if d is None:
            images.append(dict(kind='full', frames=[n], tokens=full))
            cur = None
            continue
        if not d['boxes']:   # the same picture as its base
            continue
        for b in d['boxes']:   # tile by tile: a frame's crops may spill into the next montage
            tl = (n, b, tile(b))
            if cur is not None and cur['base'] is d['base'] and k['t'] - cur['t0'] <= float(c['montageSec']) and pack(cur['tiles'] + [tl]):
                cur['tiles'].append(tl)
                if cur['frames'][-1] != n:
                    cur['frames'].append(n)
            else:
                cur = dict(kind='montage', base=d['base'], t0=k['t'], frames=[n], tiles=[tl])
                images.append(cur)
    for im in images:
        if im['kind'] == 'montage':
            im['size'], places = pack(im['tiles'])
            im['tiles'] = [(n, b, (x, y, t[2])) for (n, b, t), (x, y) in zip(im['tiles'], places)]
            im['tokens'] = claude_tokens(*im['size'])
            im['base'] = ix[id(im['base'])]
            im.pop('t0', None)
    return images

def pack(tiles):
    """Shelf packing in time order at the row width (max tile .. 1568 px, 28 px steps) with the least area; None when the montage
    would exceed 1568 px or 1568 patches (Claude would shrink it), else ((w, h), [(x, y)])."""
    best = None
    if len(tiles) == 1:
        return tiles[0][2][:2], [(0, 0)]
    for lim in range(max(t[2][0] for t in tiles), 1569, 28):
        x = y = rh = mw = 0
        out = []
        for _n, _b, (tw, th, _s) in tiles:
            if x and x + tw > lim:
                x, y, rh = 0, y + rh, 0
            out.append((x, y))
            x, rh, mw = x + tw, max(rh, th), max(mw, x + tw)
        size = (mw, y + rh)
        if size[1] <= 1568 and (size[0] // 28) * (size[1] // 28) <= 1568 and (best is None or size[0] * size[1] < best[0][0] * best[0][1]):
            best = (size, out)
    return best

def fill(kept, resample, masks, value, covered, p, mu_tol, held=()):
    """The safety net, even over the budget: a 0.5 s sample or a held screen (a candidate state: short holds too) that no kept
    frame shows to detect.fillCoverage of its block value (the pointer and animation aside) is a gap; a gap run gets one more
    keyframe until none is left, so does a stretch of >= detect.fillSec. Returns the fills [{t0, t1, t}]."""
    floor = float(CFG['detect']['fillCoverage'])
    fsec, need, out = float(CFG['detect']['fillSec']), max(p['fill_cover'], floor), []
    stack = dict(n=-1)

    def gap(sm):
        sm['shw'], tot = 1.0, float(sm['u'].sum())
        if tot <= 0:
            return False
        sm['shw'] = 0.0
        if stack['n'] != len(kept):   # every kept frame's block means as one array
            stack.update(n=len(kept), mu=np.stack([k['mu'] for k in kept]), t=np.array([k['t'] for k in kept]))
        bound = ((np.abs(stack['mu'] - sm['mu'][None]) < mu_tol) * sm['u'][None]).sum(axis=(1, 2)) / tot   # >= the shown share (pixels only remove)
        near = np.argsort(np.abs(stack['t'] - sm['t']))[:3]   # a scrolled screen matches the nearest frames by shift, not by means
        for j in dict.fromkeys([int(x) for x in np.argsort(-bound)[:3]] + [int(x) for x in near]):   # pixel tests on the 3 best + the 3 nearest only
            if bound[j] <= sm['shw'] and j not in near:
                continue
            sm['shw'] = max(sm['shw'], float(sm['u'][covered(sm, kept[j], False)].sum()) / tot)
            if sm['shw'] >= need:   # shown: no need for the exact share
                return False
        k1 = max((k for k in kept if k['t'] < sm['t']), key=lambda k: k['t'], default=None)
        k2 = min((k for k in kept if k['t'] > sm['t']), key=lambda k: k['t'], default=None)
        if k1 is not None and k2 is not None:   # a blend of the kept frames around it (a cross-fade) is no screen of its own
            x1, x2, y = k1['mu'].ravel(), k2['mu'].ravel(), sm['mu'].ravel()
            a_ = float(np.clip(np.dot(y - x2, x1 - x2) / max(1e-6, float(np.dot(x1 - x2, x1 - x2))), 0, 1))
            if 0.05 < a_ < 0.95 and float(np.mean(np.abs(y - (a_ * x1 + (1 - a_) * x2)) < 2.5)) >= 0.97:
                sm['shw'] = need
                return False
        return True

    def close(run):
        while run and (run[-1]['t'] - run[0]['t'] + 0.5 >= fsec or min((x['shw'] for x in run if not x['busy']), default=1.0) < floor):
            mid = run[len(run) // 2] if run[-1]['t'] - run[0]['t'] + 0.5 >= fsec else min((x for x in run if not x['busy']), key=lambda x: x['shw'])
            c = dict(t=mid['t'], g=mid['g'], mu=mid['mu'], kind='coverage-fill', w=1.0, red=False, anim=mid['anim'], why='coverage fill', curb=mid['curb'], ev=None, forced=True)
            value(c)
            c['gain'] = 0.0
            kept.append(c)
            out.append(dict(t0=run[0]['t'], t1=round(run[-1]['t'] + 0.5, 2), t=mid['t'], cand=c))
            left = [x for x in run if gap(x)]
            parts, cur_ = [], []
            for x in left:   # what the new frame still leaves open, split into runs
                if cur_ and x['t'] - cur_[-1]['t'] > 0.51:
                    parts.append(cur_)
                    cur_ = []
                cur_.append(x)
            parts.append(cur_)
            run = max(parts, key=len)
            for q_ in parts:
                if q_ is not run:
                    close(q_)
    run, last, bl = [], None, None
    for t, g in resample():
        am, cb, moving, _, busy = masks[min(len(masks) - 1, int(t * 2))] if masks else (None, [], False, None, False)
        if moving:   # mid-scroll or mid-fade: no screen state of its own (the scroll steps and the settled end cover it)
            close(run)
            run, last = [], None
            continue
        bl = bl or Blocks(g.shape[1], g.shape[0], KP['B'])
        sm = dict(t=t, g=g, mu=bl.mean(g), anim=am, curb=cb, busy=busy)   # busy: mid-change, no screen state of its own (only the stretch rule)
        if last is not None and not last['gap'] and cv2.countNonZero(cv2.threshold(cv2.absdiff(g, last['g']), 24, 255, cv2.THRESH_BINARY)[1]) < 8:
            sm.update(u=last['u'], shw=last['shw'], gap=False)   # the same screen as a shown sample: shown (fills only add)
        else:
            value(sm)
            sm['gap'] = gap(sm)
        isgap = sm['gap']
        last = sm
        if isgap:
            run.append(sm)
        else:
            close(run)
            run = []
    close(run)
    for c in sorted(held, key=lambda c: c['t']):   # a screen held between two samples (0.3-0.5 s): the candidate itself
        if not any(c is k for k in kept) and gap(c) and c['shw'] < floor:
            kept.append(c)
            out.append(dict(t0=c['t'], t1=c['t'], t=c['t'], cand=c))
    return out

def load_sidecar(fj, dur):
    """A sidecar action log next to the media (pokey lib/browser.py record(), phoney.py events): [{t, action, target, box, text}]
    with t in seconds from the recording start (`start` epoch ms, else the file time minus the duration)."""
    sp = (fj.get('sidecars') or {}).get('events')
    j = load_json(sp) if sp else None
    if not isinstance(j, dict) or not isinstance(j.get('events'), list):
        return [], None
    start = j.get('start')
    if start is None:
        try:
            start = osp.getmtime(fj.get('link') or fj['file']) * 1000 - dur * 1000
        except OSError:
            start = None
    out = []
    for e in j['events']:
        if not isinstance(e, dict):
            continue
        try:   # one bad row is skipped, never the whole video
            t = float(e['t']) if e.get('t') is not None else (float(e['at']) - float(start)) / 1000 if e.get('at') is not None and start is not None else None
        except (TypeError, ValueError):
            continue
        if t is None or not (-0.5 <= t <= (dur or 1e9) + 0.5):
            continue
        box, size = e.get('box'), j.get('size')
        if isinstance(box, list) and len(box) == 4 and isinstance(size, list) and len(size) == 2 and all(isinstance(z, (int, float)) and z > 0 for z in size + box[2:]):   # [x, y, w, h] px -> fractions
            box = [round(box[0] / size[0], 3), round(box[1] / size[1], 3), round((box[0] + box[2]) / size[0], 3), round((box[1] + box[3]) / size[1], 3)]
        else:
            box = None
        out.append({'t': round(max(0.0, float(t)), 2), 'action': str(e.get('action') or 'action'), 'target': clip(str(e.get('target') or ''), 120),
                    'text': clip(str(e.get('text') or ''), 120), 'box': box})
    return sorted(out, key=lambda e: e['t']), str(j.get('source') or 'sidecar')

# ---- detect stage: detect.json events, frame grabs, JPEGs, montages
def detect(path, info, out_dir, fj=None):
    """The detect stage: keyframes() + sidecar actions -> detect.json events (before / after / peak frames, kinds, durations,
    revisits) and the keyframes as JPEGs (native resolution, long edge <= 2000 px) that vidy reads."""
    need_cv()
    W, H = info['width'] or 1280, info['height'] or 720
    dur = float(info.get('duration') or 0)
    side, src = load_sidecar(fj or {}, dur)
    r = keyframes(path, W, H, dur, [e['t'] for e in side])
    if r is None:
        return {'fps': float(CFG['detect']['fps']), 'duration': dur, 'events': [], 'keyframes': [], 'counts': {}, 'degraded': True, 'reason': 'no frames decoded'}   # degraded: the next index tries again
    got = r['frames_analysed'] / r['fps']
    short = f'read only to {mmss(got)} of {mmss(dur)}: what follows is not known (a damaged file, or no later picture)' if dur - got > max(1.0, 0.05 * dur) else ''
    dur = dur or got
    kept, cands = r['kept'], r['cands']
    kref = lambda n: f'k{n:03d}' if n is not None else None
    kf = []
    vc = cv2.VideoCapture(path)
    pos = {id(c): n for n, c in enumerate(kept)}
    for n, c in enumerate(kept):
        ev = r['events'][c['ev']] if c.get('ev') is not None and c['ev'] < len(r['events']) else None
        kind = c['kind'] if c['kind'] in ('start', 'scroll', 'action', 'before', 'anim-sample', 'progress', 'intermediate') or ev is None else ev['kind']
        kf.append({'ref': kref(n), 't': round(c['t'], 2), 'kind': kind, 'gain': round(c.get('gain', 0), 1), 'file': None})
        d = c.get('dl')
        if d is not None:
            kf[-1].update(base=kref(pos[id(d['base'])]), boxes=d['boxes'])
    for m, im in enumerate(r['images']):
        if im['kind'] == 'full':
            n = im['frames'][0]
            fr = grab(path, kept[n]['t'], vc)   # file named by time: a re-detect never overwrites a frame vidy read
            kf[n]['file'] = save_jpeg(fr, osp.join(out_dir, 'keyframes', f"{kref(n)}-{int(round(kept[n]['t'] * 100)):06d}.jpg"), VIDY_EDGE) if fr is not None else None
            continue
        p_ = osp.join(out_dir, 'keyframes', f"m{m:03d}-{kref(im['frames'][0])}-{int(round(kept[im['frames'][0]]['t'] * 100)):06d}.png")
        ok = montage(path, im, kept, kref, vc, p_)
        for n in im['frames']:   # a frame that cannot be decoded for its crops: whole, as before
            fr = None if ok else grab(path, kept[n]['t'], vc)
            if ok:
                kf[n]['file'] = kf[n].get('file') or p_
                kf[n].setdefault('images', []).append(p_)
            elif fr is not None:
                kf[n].update(file=save_jpeg(fr, osp.join(out_dir, 'keyframes', f"{kref(n)}-{int(round(kept[n]['t'] * 100)):06d}.jpg"), VIDY_EDGE), images=None)
                kf[n].pop('base', None)
    vc.release()
    rows = []

    def before_of(t0):   # the screen before: the last keyframe at or before the start
        n = max((m for m, k in enumerate(kept) if k['t'] <= t0 + 1e-6), default=None)
        return kref(n)

    def frames_of(ci, t0, peak=None):
        out = {'before': before_of(t0)}
        if ci is not None:
            n, v = r['cover'](cands[ci])
            if n is not None and v >= 0.9:
                out['after'] = kref(n)
                if id(cands[ci]) not in {id(k) for k in kept}:
                    out['same'] = True
        if peak is not None:
            n, v = r['cover'](cands[peak])
            if n is not None and v >= 0.9 and kref(n) != out.get('after'):
                out['peak'] = kref(n)
        return out
    for e in r['events']:
        if e['kind'] in ('start', 'ticker'):
            continue
        row = {'t': e['t0'], 't_end': e['t1'], 'kind': {'page': 'page-change'}.get(e['kind'], e['kind']), 'source': 'detect'}
        if e.get('box'):
            row['box'] = e['box']
        if e.get('area') is not None:
            row['frac'] = e['area']
        if e.get('error'):
            row['error'] = True
        if e.get('shown_until'):
            row['shown_until'] = e['shown_until']
        if e['kind'] == 'animated':
            row['dur'] = round(max(0.0, e['t1'] - e['t0']), 1)
            row['frames'] = {'before': before_of(e['t0'])}
            during = [kref(n) for n, k in enumerate(kept) if e['t0'] <= k['t'] <= e['t1'] + 0.5]
            if during:
                row['frames']['during'] = during[:3]
            after = next((kref(n) for n, k in enumerate(kept) if k['t'] > e['t1']), None)
            if after:
                row['frames']['after'] = after
        else:
            row['frames'] = frames_of(e.get('cand'), e['t0'], e.get('peak'))
        rows.append(row)
    for a, sa in zip(r['anchors'], side):   # sidecar actions: real clicks, typed text, screens
        if a['before'] is None:
            continue
        row = {'t': sa['t'], 't_end': round(cands[a['ac']]['t'], 2), 'kind': sa['action'], 'source': src, 'click': sa['action'] in ('click', 'tap')}
        row.update({k: sa[k] for k in ('target', 'text', 'box') if sa.get(k)})
        row['frames'] = {'before': frames_of(a['bc'], sa['t']).get('after') or before_of(sa['t'])}
        n, v = r['cover'](cands[a['ac']])
        if n is not None and v >= 0.9:
            row['frames']['after'] = kref(n)
        rows.append(row)
    moves, cp = [], r['cursor']
    for k, (t, x, y) in enumerate(cp):   # pointer moves: bursts split at 0.5 s pauses
        if not moves or t - moves[-1]['t_end'] > 0.5:
            moves.append({'t': t, 't_end': t, 'kind': 'cursor', 'from': list(cp[k - 1][1:]) if k and t - cp[k - 1][0] <= 1.0 else [x, y], 'to': [x, y], 'source': 'detect'})
        moves[-1].update(t_end=t, to=[x, y])
    for row in rows:   # a change right after the pointer stopped near it: a click, guessed (a sidecar says so for real)
        if row['source'] != 'detect' or row['kind'] in ('scroll', 'animated', 'transient'):
            continue
        m = max((m for m in moves if m['t_end'] <= row['t'] + 0.05 and row['t'] - m['t_end'] <= 0.6), key=lambda m: m['t_end'], default=None)
        b = row.get('box')
        if m and (row['kind'] == 'page-change' or (b and b[0] - 0.05 <= m['to'][0] <= b[2] + 0.05 and b[1] - 0.05 <= m['to'][1] <= b[3] + 0.05)):
            row['click'], row['cursor'] = 'guess', m['to']
    rows += moves
    marks = sorted([0.0, got if short else dur] + [x['t'] for x in rows] + [x['t_end'] for x in rows])   # past the last picture nothing is known: no idle
    for a, b in zip(marks, marks[1:]):
        if b - a >= float(CFG['detect']['idleSec']) and not any(x['t'] < b and x['t_end'] > a for x in rows):
            rows.append({'t': round(a, 2), 't_end': round(b, 2), 'kind': 'idle', 'source': 'detect'})
    rows.sort(key=lambda x: (x['t'], x['kind']))
    for n, row in enumerate(rows, 1):
        row['id'] = f'e{n:03d}'
    for x in r['revisits']:
        x['same_as'] = kref(x['same_as'])
    imgs = [{'kind': im['kind'], 'refs': [kref(n) for n in im['frames']], 'base': kref(im.get('base')), 'tokens': im['tokens']} for im in r['images']]
    return {**({'reason': short} if short else {}), 'fps': r['fps'], 'scaled': r['analysis'], 'duration': dur, 'events': rows, 'keyframes': kf, 'revisits': r['revisits'], 'budget': r['budget'],
            'images': len(imgs), 'imageTokens': sum(x['tokens'] for x in imgs), 'deltas': sum(1 for x in kf if x.get('base')),
            'noise': {'tau': r['tau'], 'tauMu': r['tau_mu'], 'pulse': r['pulse']}, 'msPerFrame': r['ms_per_frame'], 'fills': len(r['fills']), 'sidecar': src,
            'counts': {k: sum(1 for x in rows if x['kind'] == k) for k in sorted({x['kind'] for x in rows})}}

def grab(path, t, cap=None):
    """Seek video path to t seconds via OpenCV and return BGR frame, or None."""
    import cv2
    own = cap is None
    cap = cap or cv2.VideoCapture(path)
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000)
    ok, fr = cap.read()
    if own:
        cap.release()
    return fr if ok else None

def save_jpeg(img, out, edge):
    """Resize img so longest side <= edge px and write JPEG (quality 85) to out."""
    import cv2
    hh, ww = img.shape[:2]
    s = min(1.0, edge / max(hh, ww))
    if s < 1:
        img = cv2.resize(img, (int(ww * s), int(hh * s)), interpolation=cv2.INTER_AREA)
    os.makedirs(osp.dirname(out), exist_ok=True)
    cv2.imwrite(out, img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out

def montage(path, im, kept, kref, cap, out):
    """A delta montage (deltas()): each crop at native size (scaled only past 1568 px wide) under a label strip `kNNN m:ss
    @x,y` (where it sits on its base frame); lossless PNG, so text edges stay sharp. False when a frame cannot be decoded."""
    import cv2
    W, H = im['size']
    can = np.full((H, W, 3), 96, np.uint8)   # grey gaps between tiles
    frs = {}
    for n, b, (x, y, s) in im['tiles']:
        if n not in frs:
            frs[n] = grab(path, kept[n]['t'], cap)
        fr = frs[n]
        if fr is None:
            return False
        crop = fr[b[1]:b[3], b[0]:b[2]]
        if s < 1:
            crop = cv2.resize(crop, (max(1, int(crop.shape[1] * s)), max(1, int(crop.shape[0] * s))), interpolation=cv2.INTER_AREA)
        tw = max(TILE_MIN, crop.shape[1])
        can[y:y + TILE_LABEL, x:x + tw] = 255
        cv2.putText(can, f"{kref(n)} {mmss(kept[n]['t'])} @{b[0]},{b[1]}", (x + 4, y + 19), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv2.LINE_AA)
        can[y + TILE_LABEL:y + TILE_LABEL + crop.shape[0], x:x + crop.shape[1]] = crop
    os.makedirs(osp.dirname(out), exist_ok=True)
    cv2.imwrite(out, can, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    return True
