"""Draw the Chinese art labels (our own art) that replace English words in the game's textures.

    python -I draw_labels.py [--only name,...] [--preview out.png]     (needs Pillow: repo/work/venv-tools)

Reads translation/cn/art/labels.txt and writes translation/cn/art/labels/<name>.png (RGBA, exactly the size of
the box it goes into). cn_art.py places them into the US textures at build time (`image` lines in pieces.txt), so
the build itself needs neither Pillow nor the fonts. Fonts: Noto Serif SC (SIL Open Font License) where possible.

labels.txt, one label per block of `key value` lines, blocks separated by a blank line:
    name     reload                 file name of the piece
    size     158 42                 the box it fills (the English word's box in the US texture)
    text     装弹中
    font     NotoSerifSC-VF.ttf     a file in C:/Windows/Fonts (or a path)
    weight   900                    variable-font weight (optional)
    fill     #202020                one colour, or `top bottom` for a vertical gradient
    stroke   2 #000000              outline width and colour (optional)
    glow     4 #ffffff 1.5          glow radius, colour, strength (optional)
    rotate   -12                    degrees (optional)
    frame    3 #b01010              a box drawn round the text, width and colour (optional; a stamp)
    rough    0.25                   ink speckle: share of pixels knocked out of text and frame (optional)
    spacing  4                      extra pixels between characters (optional)
    scale_x  0.8                    squeeze the text horizontally (optional)
    outline  3 #ffffff              a second stroke outside the first (optional)
    align    left                   left (or right) in the box instead of centred (optional)
    blur     2.5                    blur the whole label (a flash or glow copy of a word; optional)
    px       36                     a fixed font size instead of the largest that fits (labels of one screen match)
    offset   4 -2                   move the text this many pixels right and down in its box (optional)
    scale_y  0.93                   squeeze the text vertically (optional; fine-tunes a fixed px)
"""
import argparse
import os
import random
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.normpath(os.path.join(HERE, "..", "..", "translation", "cn", "art"))
FONTS = "C:/Windows/Fonts"


def read_specs(path):
    specs, cur = [], {}
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if line.startswith("#"):
            continue
        if not line.strip():
            if cur:
                specs.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v.strip()
    if cur:
        specs.append(cur)
    return specs


def colour(s):
    s = s.lstrip("#")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def text_mask(spec, size_px):
    """The text drawn white on black at font size `size_px`, cropped to its ink, as an L image."""
    font = ImageFont.truetype(spec["font"] if os.path.isabs(spec["font"]) else os.path.join(FONTS, spec["font"]),
                              size_px)
    if "weight" in spec:
        font.set_variation_by_axes([int(spec["weight"])])
    gap = int(spec.get("spacing", 0))
    chars = spec["text"]
    boxes = [font.getbbox(c) for c in chars]
    adv = [font.getlength(c) for c in chars]
    w = int(sum(adv) + gap * (len(chars) - 1) + size_px)
    h = int(size_px * 2)
    im = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(im)
    x = size_px // 2
    for c, a in zip(chars, adv):
        d.text((x, size_px // 2), c, font=font, fill=255)
        x += a + gap
    im = im.crop(im.getbbox())
    sx, sy = float(spec.get("scale_x", 1)), float(spec.get("scale_y", 1))
    if sx != 1 or sy != 1:
        im = im.resize((max(1, round(im.width * sx)), max(1, round(im.height * sy))), Image.LANCZOS)
    return im


def render(spec):
    W, H = map(int, spec["size"].split())
    stroke = spec.get("stroke", "0 #000000").split()
    sw = int(stroke[0])
    glow = spec.get("glow", "").split()
    gr = int(glow[0]) if glow else 0
    frame = spec.get("frame", "").split()
    fw = int(frame[0]) if frame else 0
    outl = spec.get("outline", "").split()
    ow = int(outl[0]) if outl else 0
    pad = sw + ow + gr + (fw * 3 if fw else 0)
    rot = float(spec.get("rotate", 0))
    # the largest font size whose (rotated) result fits the box
    lo, hi, best = 6, H * 3, None
    while lo <= hi:
        mid = (lo + hi) // 2
        m = text_mask(spec, mid)
        bw, bh = m.width + 2 * pad, m.height + 2 * pad
        if rot:
            r = Image.new("L", (bw, bh), 255).rotate(rot, expand=True)
            bw, bh = r.size
        if bw <= W and bh <= H:
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    if "px" in spec:
        best = int(spec["px"])
    m = text_mask(spec, best)
    cw, ch = m.width + 2 * pad, m.height + 2 * pad
    ink = Image.new("L", (cw, ch), 0)
    ink.paste(m, (pad, pad))
    if fw:
        fr = Image.new("L", (cw, ch), 0)
        o = sw + gr
        ImageDraw.Draw(fr).rectangle([o, o, cw - 1 - o, ch - 1 - o], outline=255, width=fw)
        ink = ImageChops.lighter(ink, fr)
    # fill: one colour or a vertical gradient over the ink's height
    f = spec["fill"].split()
    top = colour(f[0])
    bot = colour(f[1]) if len(f) > 1 else top
    grad = Image.new("RGB", (cw, ch))
    gd = ImageDraw.Draw(grad)
    for y in range(ch):
        t = min(1, max(0, (y - pad) / max(1, m.height - 1)))
        gd.line([(0, y), (cw, y)], fill=tuple(round(top[k] + (bot[k] - top[k]) * t) for k in range(3)))
    if "rough" in spec:
        rnd = random.Random(spec["name"])
        share = float(spec["rough"])
        px = ink.load()
        for y in range(ch):
            for x in range(cw):
                if px[x, y] and rnd.random() < share:
                    px[x, y] = px[x, y] // 4
        ink = ink.filter(ImageFilter.GaussianBlur(0.4))
    out = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    if gr:
        gm = ink.filter(ImageFilter.MaxFilter(3)) if sw else ink
        gm = gm.filter(ImageFilter.GaussianBlur(gr / 2))
        gm = gm.point(lambda v: min(255, int(v * float(glow[2]) if len(glow) > 2 else v)))
        out.alpha_composite(Image.merge("RGBA", (*Image.new("RGB", (cw, ch), colour(glow[1])).split(), gm)))
    if ow:
        om = ink.filter(ImageFilter.MaxFilter(2 * (sw + ow) - 1)).filter(ImageFilter.GaussianBlur(1.2))
        om = om.point(lambda v: min(255, v * 2))
        out.alpha_composite(Image.merge("RGBA", (*Image.new("RGB", (cw, ch), colour(outl[1])).split(), om)))
    if sw:
        sm = ink.filter(ImageFilter.MaxFilter(2 * sw + 1))
        out.alpha_composite(Image.merge("RGBA", (*Image.new("RGB", (cw, ch), colour(stroke[1])).split(), sm)))
    out.alpha_composite(Image.merge("RGBA", (*grad.split(), ink)))
    if rot:
        out = out.rotate(rot, resample=Image.BICUBIC, expand=True)
    box = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    al = spec.get("align")
    x = 0 if al == "left" else W - out.width if al == "right" else (W - out.width) // 2
    dx, dy = (int(v) for v in spec.get("offset", "0 0").split())
    y = (H - out.height) // 2
    if not (0 <= x + dx and x + dx + out.width <= W and 0 <= y + dy and y + dy + out.height <= H):
        raise SystemExit(f"{spec['name']}: {out.width}x{out.height} at {x + dx},{y + dy} does not fit its {W}x{H} box")
    box.alpha_composite(out, (x + dx, y + dy))
    if "blur" in spec:
        box = box.filter(ImageFilter.GaussianBlur(float(spec["blur"])))
    return box


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated label names")
    ap.add_argument("--preview", help="also write all labels on a dark sheet, 3x")
    a = ap.parse_args()
    specs = read_specs(os.path.join(ART, "labels.txt"))
    only = set(a.only.split(",")) if a.only else None
    os.makedirs(os.path.join(ART, "labels"), exist_ok=True)
    done = []
    for s in specs:
        if only and s["name"] not in only:
            continue
        im = render(s)
        im.save(os.path.join(ART, "labels", s["name"] + ".png"), optimize=True)
        done.append(im)
        print(s["name"], im.size)
    if a.preview and done:
        k = 3
        W = max(i.width for i in done) * k + 20
        H = sum(i.height * k + 10 for i in done) + 10
        sheet = Image.new("RGBA", (W, H), (40, 40, 48, 255))
        y = 10
        for i in done:
            sheet.alpha_composite(i.resize((i.width * k, i.height * k), Image.NEAREST), (10, y))
            y += i.height * k + 10
        sheet.convert("RGB").save(a.preview)


if __name__ == "__main__":
    sys.exit(main())
