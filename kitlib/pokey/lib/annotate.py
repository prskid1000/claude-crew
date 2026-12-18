"""pokey annotate: red boxes (and labels) on a PNG / JPEG, image px (web: CSS px x DPR) (lib/annotate.py; Pillow replaces System.Drawing).
Usage: verb `annotate -In <image> -Rect 'x,y,w,h[,label]' ['x,y,w,h' ...] [-Out <file> | -Copy]` (pokey.py VERBS: annotate_verb);
annotate(in_, out, rect, copy) in-process. Exit codes: 0 ok · 1 bad -Rect / image / no Pillow · 2 usage.

Sections: L13-19 available · L22-29 _font · L32-70 annotate · L73-93 annotate_verb"""
import os.path as osp
import re

from _kit import cli
from _kit.config import split_list


def available():
    """Return True if Pillow (PIL) is installed and importable."""
    try:
        import PIL   # noqa: F401
        return True
    except ImportError:
        return False


def _font(size):
    from PIL import ImageFont
    for f in ('arialbd.ttf', 'DejaVuSans-Bold.ttf', 'Arial Bold.ttf', 'LiberationSans-Bold.ttf'):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def annotate(in_, out='', rect=(), copy=False):
    """Draw labeled red rectangles on an image, returning 'annotated <out> (<n> rect)'."""
    rect = split_list(list(rect or []), ';')   # one box each, its commas stay
    for r in rect:
        if len([x for x in r.split(',', 4)[:4] if re.fullmatch(r'-?\d+(\.\d+)?', x.strip())]) != 4:
            raise RuntimeError(f"-Rect '{r}': want 'x,y,w,h[,label]', numbers in image px")
    if not available():
        raise RuntimeError('annotate needs Pillow (pip install pillow): elsewhere mark() before shot(), or name the element in the check note')
    from PIL import Image, ImageDraw
    src = osp.abspath(in_)
    if not osp.isfile(src):
        raise RuntimeError(f"Cannot find path '{src}' because it does not exist.")
    if not out and copy:
        b, e = osp.splitext(src)
        out = f'{b}-marked{e}'
    out = out or src
    with Image.open(src) as im0:
        img = im0.convert('RGBA')
    k = max(1.0, img.width / 1300)   # sizes grow with the image
    lay = Image.new('RGBA', img.size, (0, 0, 0, 0))
    g, red = ImageDraw.Draw(lay), (220, 38, 38, 230)
    font = _font(int(round(15 * k * 96 / 72)))   # 15 pt bold, as GDI drew it
    for r in rect:
        p = r.split(',', 4)
        x, y, w, h = (float(v) for v in p[:4])
        g.rectangle([x, y, x + w, y + h], outline=red, width=max(1, int(round(4 * k))))
        if len(p) >= 5 and p[4]:   # label above the box, else below; kept inside the image
            bb = g.textbbox((0, 0), p[4], font=font)
            sw, sh = bb[2] - bb[0], bb[3] - bb[1]
            lx = max(0, min(x, img.width - sw - 2))
            ly = y - 30 * k if y - 30 * k >= 0 else min(y + h + 4 * k, img.height - sh - 2)
            g.rectangle([lx, ly, lx + sw + 8 * k, ly + sh + 2 * k + bb[1]], fill=red)
            g.text((lx + 4 * k, ly + k), p[4], font=font, fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img, lay)
    if re.search(r'\.jpe?g$', out, re.I):
        img.convert('RGB').save(out, 'JPEG')
    else:
        img.save(out, 'PNG')
    return f'annotated {out} ({len(rect)} rect)'


def annotate_verb(*tokens):
    """The annotate verb: -Rect takes every value up to the next flag (a box keeps its commas)."""
    named, i, t = {'rect': []}, 0, [str(x) for x in tokens]
    names = {'in': 'in_', 'out': 'out', 'rect': 'rect', 'copy': 'copy'}
    while i < len(t):
        m = re.match(r'^-(\w+)$', t[i])
        hit = [v for k, v in names.items() if m and k.startswith(m.group(1).lower())]
        if len(hit) != 1:
            cli.stop(f'annotate: unknown or ambiguous parameter {t[i]}' if m else f"annotate: A positional parameter cannot be found that accepts argument '{t[i]}': name it (valid: -In -Out -Rect -Copy)")
        i += 1
        if hit[0] == 'copy':
            named['copy'] = True
            continue
        vals = []
        while i < len(t) and not re.match(r'^-[A-Za-z]\w*$', t[i]):
            vals.append(t[i])
            i += 1
        named[hit[0]] = vals if hit[0] == 'rect' else ' '.join(vals)
    if not named.get('in_'):
        cli.stop('annotate: missing -In.')
    return annotate(**named)
