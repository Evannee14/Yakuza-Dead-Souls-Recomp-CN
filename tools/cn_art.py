#!/usr/bin/env python3
"""Chinese edition: put 美希命's Chinese art pieces into the US game's textures (DDS, DXT3/DXT5).

Some textures hold several labels in one image (the pause screen's hero atlas, the skill-soul pictures). The
US release redrew them in English AND moved the pieces, so the patch's Japanese-layout file cannot replace the
US one: the US screens read the pieces at the US positions. This copies each Chinese piece from the patch's
texture into the place of its English counterpart in the US texture:

    python -I tools/cn_art.py --us <US texture> --cn <patch's texture> --out <file> [--table <pieces.txt>]

The table (translation/cn/art/pieces.txt) holds only rectangles, so it goes in git; the output is built at
install time from the player's files (cn_merge.py calls build() for the files the table names).

Table: a `file: <glob of the path under USRDIR>` line starts a section for the files it matches (several
sections may match one file; they apply in order); then
    clear  x0 y0 x1 y1                    make a rectangle of the US texture transparent
    from us|cn <path> as <name>           another texture as a source (the US game's or the patch's; the path
                                          may go into archives: data/2d/cse.par/pjz_title.par/x.dds)
    patch  x0 y0 x1 y1  dx dy feather     cover the rectangle with the untouched picture's pixels (dx, dy) away,
                                          blended in over `feather` pixels at the edges (erases a logo)
    mono <name> x0 y0 x1 y1  x0 y0 x1 y1 tone
                                          draw <name>'s rectangle into the second in grey (brightest channel * tone
                                          / 255), green channel only (the loading pictures)
    grey <name> x0 y0 x1 y1  x0 y0 x1 y1 tone
                                          the same into all three channels, opaque (the boot screen's logo)
    piece  x0 y0 x1 y1  x0 y0 x1 y1 [how] take the patch's rectangle (first) into the US rectangle (second): the
                                          US rectangle is cleared, the piece is scaled down to fit it if larger
                                          (keeping its shape), centred vertically and placed as `how` says:
                                          left (default), center, fit (scaled up or down to fill), copy (as is,
                                          same size)
    glow   x0 y0 x1 y1  x0 y0 x1 y1       the blurred white copy the game draws behind a selected word: the US
                                          texture's first rectangle (where a piece was put already) is scaled
                                          into the second (shape not kept) and blurred
    image  name  x0 y0 x1 y1             our own Chinese label (translation/cn/art/labels/<name>.png, drawn by
                                          tools/cn_text/draw_labels.py at the rectangle's size) into the US
                                          rectangle, which is cleared first
    over   name  x0 y0 x1 y1             the same without clearing (a glyph on a tile or button)
    erase  x0 y0 x1 y1  light|dark T [g] [h|v|hv]
                                          take the letters off a tile: pixels lighter (darker) than luminance T,
                                          and their neighbours g pixels round (default 1), are filled in from the
                                          rest of the rectangle, interpolated along rows (h), columns (v) or both
                                          (hv, default), so the tile stays
Rectangles are x0 y0 x1 y1, x1/y1 exclusive, in pixels of the top mip level. # starts a comment.
A `file:` glob may name a file inside an archive: `data/2d/cse.par/pjz_chase.par/2d_jm_chase.dds`
(cn_merge.py applies it while it rebuilds the archive).

Only the blocks a piece or a clear touches are decoded and encoded again (in the US texture's own format);
all other bytes stay as they are. A texture with mip levels keeps them unchanged (the US ones have none).
"""
import argparse, fnmatch, math, os, struct, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(HERE, "..", "translation", "cn", "art", "pieces.txt")
LABELS = os.path.join(HERE, "..", "translation", "cn", "art", "labels")
EXTRA_LABELS = {}   # label name -> PNG path outside git (add_karaoke: the karaoke minigame's lyric pictures)


def label_path(name):
    return EXTRA_LABELS.get(name) or os.path.join(LABELS, name + ".png")


KARAOKE = "data/minigame/karaoke.par/"


# the song select's lyric previews: their boxes in the US sheet, by song (the key in the lyric pictures' names)
FIRST_SHEET = "data/2d/cse.par/pjz_mg_karaoke_window.par/2d_jm_mg_karaoke_text.dds"
FIRST_LINE = {"kitto": (7, 261, 331, 286), "kamuro": (6, 293, 332, 318), "summer": (8, 325, 330, 350),
              "aishu": (7, 357, 308, 381), "party": (8, 389, 308, 414), "shootingstar": (9, 421, 331, 445),
              "haruka": (348, 261, 620, 287), "machi": (349, 293, 656, 319), "duet": (347, 325, 628, 351),
              "rain": (347, 357, 644, 382), "get": (347, 389, 617, 415)}


def add_karaoke(sections, folder):
    """--karaoke <folder>: the karaoke minigame's lyric pictures in Chinese, one <picture>.png (512x64, drawn by
    _scratch/karaoke/minigame_art.py from the player's sheet of official lyrics) per lyric entry of karaoke.par
    (2d_*_ok_<song>NN.dds), and first_<song>.png for the song list's lyric previews (FIRST_LINE). Kept outside git
    like the cutscene lyrics; each becomes an art section that replaces the US picture. Returns the number of
    pictures."""
    n = 0
    for f in sorted(os.listdir(folder)):
        name = f[:-4].lower()
        if f.lower().endswith(".png") and name[6:] in FIRST_LINE and name.startswith("first_"):
            # the song list's lyric preview (first line of each song), drawn by _scratch/karaoke/first_art.py
            EXTRA_LABELS[name] = os.path.join(folder, f)
            r = FIRST_LINE[name[6:]]
            sections.append((FIRST_SHEET, [("clear", r, None, None), ("image", name, r, None)]))
            n += 1
            continue
        if not f.lower().endswith(".png") or "_ok_" not in f.lower():
            continue
        name = f[:-4].lower()
        EXTRA_LABELS[name] = os.path.join(folder, f)
        sections.append((KARAOKE + "*" + name + ".dds", [("image", name, (0, 0, 512, 64), None)]))
        n += 1
    return n


# ---- DDS / DXT ------------------------------------------------------------------------------------

class Dds:
    def __init__(self, data):
        if data[:4] != b"DDS " or struct.unpack_from("<I", data, 4)[0] != 124:
            raise ValueError("not a DDS file")
        self.h, self.w = struct.unpack_from("<II", data, 12)
        self.fmt = data[84:88]
        if self.fmt not in (b"DXT1", b"DXT3", b"DXT5"):
            raise ValueError(f"unsupported DDS format {self.fmt!r}")
        self.data = bytearray(data)
        self.bw = (self.w + 3) // 4
        self.bs = 8 if self.fmt == b"DXT1" else 16
        self.cache = {}

    def off(self, bx, by):
        return 128 + (by * self.bw + bx) * self.bs

    def block(self, bx, by):
        k = (bx, by)
        if k not in self.cache:
            o = self.off(bx, by)
            self.cache[k] = decode(self.fmt, self.data[o:o + self.bs])
        return self.cache[k]

    def get(self, x, y):
        return self.block(x >> 2, y >> 2)[(y & 3) * 4 + (x & 3)]

    def put(self, x, y, px):
        b = self.block(x >> 2, y >> 2)
        b[(y & 3) * 4 + (x & 3)] = px
        self.dirty.add((x >> 2, y >> 2))

    def flush(self):
        for bx, by in sorted(self.dirty):
            o = self.off(bx, by)
            self.data[o:o + self.bs] = encode(self.fmt, self.cache[(bx, by)])
        self.dirty = set()

    dirty = set()


def rgb565(c):
    return [((c >> 11) & 31) * 255 // 31, ((c >> 5) & 63) * 255 // 63, (c & 31) * 255 // 31]


def decode(fmt, b):
    if fmt == b"DXT1":
        # opaque four-colour blocks; a three-colour block (c0 <= c1) has black-transparent index 3
        c0, c1 = struct.unpack_from("<HH", b, 0)
        p0, p1 = rgb565(c0), rgb565(c1)
        if c0 > c1:
            pal = [p0 + [255], p1 + [255], [(2 * p0[k] + p1[k]) // 3 for k in range(3)] + [255],
                   [(p0[k] + 2 * p1[k]) // 3 for k in range(3)] + [255]]
        else:
            pal = [p0 + [255], p1 + [255], [(p0[k] + p1[k]) // 2 for k in range(3)] + [255], [0, 0, 0, 0]]
        idx = struct.unpack_from("<I", b, 4)[0]
        return [list(pal[(idx >> (2 * i)) & 3]) for i in range(16)]
    if fmt == b"DXT3":
        a = int.from_bytes(b[:8], "little")
        alpha = [((a >> (4 * i)) & 15) * 17 for i in range(16)]
    else:
        a0, a1 = b[0], b[1]
        if a0 > a1:
            pal = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
        else:
            pal = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
        bits = int.from_bytes(b[2:8], "little")
        alpha = [pal[(bits >> (3 * i)) & 7] for i in range(16)]
    c0, c1 = struct.unpack_from("<HH", b, 8)
    p0, p1 = rgb565(c0), rgb565(c1)
    pal = [p0, p1, [(2 * p0[k] + p1[k]) // 3 for k in range(3)], [(p0[k] + 2 * p1[k]) // 3 for k in range(3)]]
    idx = struct.unpack_from("<I", b, 12)[0]
    return [pal[(idx >> (2 * i)) & 3] + [alpha[i]] for i in range(16)]


def to565(p):
    return ((p[0] * 31 + 127) // 255) << 11 | ((p[1] * 63 + 127) // 255) << 5 | ((p[2] * 31 + 127) // 255)


def encode(fmt, px):
    if fmt == b"DXT1":
        ab = b""            # no alpha: the four-colour mode below (c0 > c1) is opaque
    elif fmt == b"DXT3":
        a = 0
        for i, p in enumerate(px):
            a |= ((p[3] + 8) // 17) << (4 * i)
        ab = a.to_bytes(8, "little")
    else:
        vals = [p[3] for p in px]
        hi, lo = max(vals), min(vals)
        if hi == lo:
            ab = bytes((hi, lo)) + bytes(6)
        else:
            pal = [hi, lo] + [((7 - i) * hi + i * lo) // 7 for i in range(1, 7)]
            bits = 0
            for i, v in enumerate(vals):
                bits |= min(range(8), key=lambda k: abs(pal[k] - v)) << (3 * i)
            ab = bytes((hi, lo)) + bits.to_bytes(6, "little")
    # colour: endpoints from the visible pixels' extremes along the brightest-minus-darkest axis
    vis = [p for p in px if p[3] > 0] or px
    lum = lambda p: 2 * p[0] + 5 * p[1] + p[2]
    e0, e1 = max(vis, key=lum), min(vis, key=lum)
    c0, c1 = to565(e0), to565(e1)
    if c0 < c1:
        c0, c1 = c1, c0
    elif c0 == c1:
        return ab + struct.pack("<HHI", c0, c1, 0)
    p0, p1 = rgb565(c0), rgb565(c1)
    pal = [p0, p1, [(2 * p0[k] + p1[k]) // 3 for k in range(3)], [(p0[k] + 2 * p1[k]) // 3 for k in range(3)]]
    idx = 0
    for i, p in enumerate(px):
        k = min(range(4), key=lambda j: sum((pal[j][t] - p[t]) ** 2 for t in range(3)))
        idx |= k << (2 * i)
    return ab + struct.pack("<HHI", c0, c1, idx)


# ---- pieces --------------------------------------------------------------------------------------

def sample(src, r, sw, sh):
    """The patch's rectangle r resampled to sw x sh: each output pixel averages the source area it covers
    (colour weighted by alpha, so transparent pixels do not darken the edges)."""
    x0, y0, x1, y1 = r
    w, h = x1 - x0, y1 - y0
    out = []
    for j in range(sh):
        fy0, fy1 = y0 + j * h / sh, y0 + (j + 1) * h / sh
        row = []
        for i in range(sw):
            fx0, fx1 = x0 + i * w / sw, x0 + (i + 1) * w / sw
            acc, tot = [0.0] * 4, 0.0
            for y in range(math.floor(fy0), math.ceil(fy1)):
                wy = min(fy1, y + 1) - max(fy0, y)
                for x in range(math.floor(fx0), math.ceil(fx1)):
                    wx = min(fx1, x + 1) - max(fx0, x)
                    p = src.get(x, y)
                    k = wx * wy
                    acc[0] += p[0] * p[3] * k; acc[1] += p[1] * p[3] * k; acc[2] += p[2] * p[3] * k
                    acc[3] += p[3] * k; tot += k
            row.append([int(acc[c] / acc[3] + .5) if acc[3] else 0 for c in range(3)] + [int(acc[3] / tot + .5)])
        out.append(row)
    return out


def clear(us, r):
    x0, y0, x1, y1 = r
    for y in range(y0, y1):
        for x in range(x0, x1):
            us.put(x, y, [0, 0, 0, 0])


def piece(us, cn, s, d, how):
    sw, sh = s[2] - s[0], s[3] - s[1]
    dw, dh = d[2] - d[0], d[3] - d[1]
    clear(us, d)
    if how == "copy":
        w, h = sw, sh
    else:
        k = min(dw / sw, dh / sh)
        if how != "fit":
            k = min(k, 1.0)
        w, h = max(1, round(sw * k)), max(1, round(sh * k))
    px = sample(cn, s, w, h)
    x = d[0] + (0 if how in ("left", "copy") else (dw - w) // 2)
    y = d[1] + (0 if how == "copy" else (dh - h) // 2)
    for j in range(h):
        for i in range(w):
            if 0 <= x + i < us.w and 0 <= y + j < us.h:
                us.put(x + i, y + j, px[j][i])


def glow(us, s, d):
    w, h = d[2] - d[0], d[3] - d[1]
    px = sample(us, s, w, h)
    a = [[p[3] for p in row] for row in px]
    for _ in range(2):  # 3x3 box blur, twice
        a = [[sum(a[yy][xx] for yy in range(max(0, y - 1), min(h, y + 2)) for xx in range(max(0, x - 1), min(w, x + 2)))
              / ((min(h, y + 2) - max(0, y - 1)) * (min(w, x + 2) - max(0, x - 1))) for x in range(w)] for y in range(h)]
    clear(us, d)
    for y in range(h):
        for x in range(w):
            us.put(d[0] + x, d[1] + y, [255, 255, 255, min(255, int(a[y][x] * 1.6 + .5))])


def read_png(path):
    """8-bit RGBA or RGB PNG (non-interlaced) -> (w, h, rows of [r, g, b, a])"""
    d = open(path, "rb").read()
    if d[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path}: not a PNG")
    o, idat, w = 8, b"", 0
    while o < len(d):
        n, t = struct.unpack_from(">I4s", d, o)
        c = d[o + 8:o + 8 + n]
        if t == b"IHDR":
            w, h, depth, ctype, _, _, lace = struct.unpack(">IIBBBBB", c)
            if depth != 8 or ctype not in (2, 6) or lace:
                raise ValueError(f"{path}: only 8-bit RGB/RGBA, non-interlaced")
            bpp = 4 if ctype == 6 else 3
        elif t == b"IDAT":
            idat += c
        o += 12 + n
    raw, stride, prev, rows, p = zlib.decompress(idat), w * bpp, bytearray(w * bpp), [], 0
    for y in range(h):
        f, line = raw[p], bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append([list(line[i:i + bpp]) + ([] if bpp == 4 else [255]) for i in range(0, stride, bpp)])
        prev = line
    return w, h, rows


def erase(us, r, mode, t, grow=1, way="hv"):
    x0, y0, x1, y1 = r
    w, h = x1 - x0, y1 - y0
    px = [[us.get(x0 + i, y0 + j) for i in range(w)] for j in range(h)]
    lum = lambda p: .3 * p[0] + .59 * p[1] + .11 * p[2]
    m = [[(lum(p) > t if mode == "light" else lum(p) < t) and p[3] > 32 for p in row] for row in px]
    g = grow
    m = [[any(m[jj][ii] for jj in range(max(0, j - g), min(h, j + g + 1)) for ii in range(max(0, i - g), min(w, i + g + 1)))
          for i in range(w)] for j in range(h)]

    def fill(line, mask):
        """values for the masked places of one line, interpolated between the nearest clear ones"""
        out, n = {}, len(line)
        i = 0
        while i < n:
            if not mask[i]:
                i += 1
                continue
            k = i
            while k < n and mask[k]:
                k += 1
            a = line[i - 1] if i > 0 else None
            b = line[k] if k < n else None
            for q in range(i, k):
                if a and b:
                    f = (q - i + 1) / (k - i + 1)
                    out[q] = [a[c] + (b[c] - a[c]) * f for c in range(4)]
                elif a or b:
                    out[q] = list(a or b)
            i = k
        return out

    hv = [fill(px[j], m[j]) if "h" in way else {} for j in range(h)]
    vv = [fill([px[j][i] for j in range(h)], [m[j][i] for j in range(h)]) if "v" in way else {} for i in range(w)]
    for j in range(h):
        for i in range(w):
            if m[j][i]:
                c = [v for v in (hv[j].get(i), vv[i].get(j)) if v]
                if c:
                    us.put(x0 + i, y0 + j, [int(sum(v[k] for v in c) / len(c) + .5) for k in range(4)])


def image(us, name, d, keep=False):
    w, h, rows = read_png(label_path(name))
    if not keep:
        clear(us, d)
    x0 = d[0] + (d[2] - d[0] - w) // 2
    y0 = d[1] + (d[3] - d[1] - h) // 2
    for j in range(h):
        for i in range(w):
            p = rows[j][i]
            if p[3] and 0 <= x0 + i < us.w and 0 <= y0 + j < us.h:
                if keep and p[3] < 255:  # blend over what is there
                    q, a = us.get(x0 + i, y0 + j), p[3] / 255
                    p = [int(p[c] * a + q[c] * (1 - a) + .5) for c in range(3)] + [max(p[3], q[3])]
                us.put(x0 + i, y0 + j, p)


def channels(p, order):
    """pixel p with its colour channels taken in `order` (e.g. "brg": red from blue, green from red, blue from
    green; a pink copy of a blue button), alpha kept"""
    return p if not order else [p["rgb".index(order[0])], p["rgb".index(order[1])], p["rgb".index(order[2])], p[3]]


def patch(us, orig, d, dx, dy, feather, order=None):
    """Cover rectangle d with the untouched picture's pixels (dx, dy) away (grunge from beside the logo),
    blended in over `feather` pixels at the edges so no seam shows; `order` recolours them (see channels)."""
    for y in range(d[1], d[3]):
        for x in range(d[0], d[2]):
            e = min(x - d[0], d[2] - 1 - x, y - d[1], d[3] - 1 - y) + 1
            a = 255 if e >= feather else e * 255 // feather
            p = channels(orig.get(min(max(x + dx, 0), us.w - 1), min(max(y + dy, 0), us.h - 1)), order)   # kept inside
            q = us.get(x, y)
            us.put(x, y, [(p[c] * a + q[c] * (255 - a) + 127) // 255 for c in range(4)])


def column(us, orig, d, sx, sy, order=None):
    """Fill rectangle d with one column of the untouched picture, from (sx, sy) down: a button's plain middle
    stretched over the word on it (its gradient runs top to bottom)."""
    for y in range(d[1], d[3]):
        p = channels(orig.get(sx, sy + y - d[1]), order)
        for x in range(d[0], d[2]):
            us.put(x, y, list(p))


def row(us, orig, d, sx, sy, order=None):
    """Fill rectangle d with one row of the untouched picture, from (sx, sy) rightwards: a bar's flat middle
    (its shading runs left to right) without the word on it."""
    for x in range(d[0], d[2]):
        p = channels(orig.get(sx + x - d[0], sy), order)
        for y in range(d[1], d[3]):
            us.put(x, y, list(p))


def letters(us, cn, r, dx, dy, shadow=None):
    """The patch's lettering in rectangle r moved by (dx, dy) onto what is there. r's first and last rows must be
    clean (above and below the word): their average is the patch's background. Without `shadow`, the patch's
    picture minus that background is added (its characters and their shadow). With `shadow` (a strength in %),
    the US lettering's look: each pixel is so much character as it is brighter than the background (0..256 of
    the way to white), drawn in white over a soft shadow, the characters moved one pixel down and right and
    blurred over 5 x 5, darkening what is under them by up to `shadow` %."""
    x0, y0, x1, y1 = r
    cover = {}
    for x in range(x0, x1):
        t, b = cn.get(x, y0), cn.get(x, y1 - 1)
        bg = [(t[c] + b[c]) // 2 for c in range(3)]
        den = sum(255 - bg[c] for c in range(3))
        for y in range(y0, y1):
            tx, ty = x + dx, y + dy
            if not (0 <= tx < us.w and 0 <= ty < us.h):
                continue
            p = cn.get(x, y)
            if shadow is None:
                q = us.get(tx, ty)
                us.put(tx, ty, [min(255, max(0, q[c] + p[c] - bg[c])) for c in range(3)] + [q[3]])
            else:
                cover[(tx, ty)] = min(256, max(0, sum(p[c] - bg[c] for c in range(3)) * 256 // den)) if den > 0 else 0
    if shadow is None:
        return
    for ty in range(y0 + dy - 1, y1 + dy + 4):
        for tx in range(x0 + dx - 1, x1 + dx + 4):
            if not (0 <= tx < us.w and 0 <= ty < us.h):
                continue
            sm = sum(cover.get((tx - 1 + i, ty - 1 + j), 0) for i in range(-2, 3) for j in range(-2, 3)) // 25
            d = min(256, 2 * sm) * shadow // 100
            a, q = cover.get((tx, ty), 0), us.get(tx, ty)
            us.put(tx, ty, [(255 * a + (q[c] * (256 - d) // 256) * (256 - a)) // 256 for c in range(3)] + [q[3]])


def dilate(m, w, h, r):
    """boolean grid m (rows of w) grown by r in every direction (a square)"""
    out = []
    for row in m:                          # across, by prefix sums
        ps = [0]
        for v in row:
            ps.append(ps[-1] + v)
        out.append([ps[min(w, x + r + 1)] > ps[max(0, x - r)] for x in range(w)])
    res = [[False] * w for _ in range(h)]
    for x in range(w):                     # then down
        ps = [0]
        for y in range(h):
            ps.append(ps[-1] + out[y][x])
        for y in range(h):
            res[y][x] = ps[min(h, y + r + 1)] > ps[max(0, y - r)]
    return res


def unletter(us, orig, d, col):
    """Erase the lettering of the current picture (the patch's card, after `base cn`) in rectangle d using the
    untouched US picture (the same photo under other lettering). Letters are white or the outline colour `col`;
    where the two differ, a letter pixel of ours takes the US pixel unless the US has a letter there too; those
    holes are filled from around, ring by ring (5x5 average of the pixels already known)."""
    x0, y0, x1, y1 = d
    w, h = x1 - x0, y1 - y0
    cur = [[us.get(x0 + i, y0 + j) for i in range(w)] for j in range(h)]
    ref = [[orig.get(x0 + i, y0 + j) for i in range(w)] for j in range(h)]

    def letter(p):
        lo, hi = min(p[:3]), max(p[:3])
        return (lo >= 235 and hi - lo < 28) or max(abs(p[k] - col[k]) for k in range(3)) < 55

    diff = [[max(abs(cur[j][i][k] - ref[j][i][k]) for k in range(3)) > 40 for i in range(w)] for j in range(h)]
    near = dilate(diff, w, h, 4)
    ours = dilate([[near[j][i] and letter(cur[j][i]) for i in range(w)] for j in range(h)], w, h, 2)
    theirs = dilate([[near[j][i] and letter(ref[j][i]) for i in range(w)] for j in range(h)], w, h, 2)
    known = [[True] * w for _ in range(h)]
    holes = []
    for j in range(h):
        for i in range(w):
            if ours[j][i]:
                if theirs[j][i]:
                    known[j][i] = False
                    holes.append((i, j))
                else:
                    cur[j][i] = list(ref[j][i])
    while holes:
        new = []
        for i, j in holes:
            acc, n = [0, 0, 0, 0], 0
            for jj in range(max(0, j - 2), min(h, j + 3)):
                for ii in range(max(0, i - 2), min(w, i + 3)):
                    if known[jj][ii]:
                        q = cur[jj][ii]
                        acc = [acc[k] + q[k] for k in range(4)]
                        n += 1
            if n:
                new.append((i, j, [(acc[k] + n // 2) // n for k in range(4)]))
        if not new:
            break
        for i, j, p in new:
            cur[j][i] = p
            known[j][i] = True
        holes = [(i, j) for i, j in holes if not known[j][i]]
    for j in range(h):
        for i in range(w):
            if ours[j][i]:
                us.put(x0 + i, y0 + j, cur[j][i])


def mono(us, src, s, d, tone, rgb=False):
    """src's rectangle s resampled to d and drawn in grey (its brightness times tone/255) into the green
    channel, which is all the loading pictures use (the game shows them grey)."""
    w, h = d[2] - d[0], d[3] - d[1]
    px = sample(src, s, w, h)
    for j in range(h):
        for i in range(w):
            p = px[j][i]
            x, y = d[0] + i, d[1] + j
            if p[3] and 0 <= x < us.w and 0 <= y < us.h:
                v = max(p[0], p[1], p[2]) * tone // 255
                q = list(us.get(x, y))
                for c in ((0, 1, 2) if rgb else (1,)):
                    q[c] = (q[c] * (255 - p[3]) + v * p[3] + 127) // 255
                if rgb:
                    q[3] = 255
                us.put(x, y, q)


def order(w, at, path, n):
    """an optional channel order word (patch, column)"""
    if len(w) <= at:
        return None
    if sorted(w[at]) != ["b", "g", "r"]:
        raise ValueError(f"{path}:{n}: bad channel order {w[at]!r}")
    return w[at]


def read_table(path):
    sections, cur = [], None
    for n, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        w = line.split()
        if w[0] == "file:":
            cur = (w[1], [])
            sections.append(cur)
        elif w[0] == "clear" and cur and len(w) == 5:
            cur[1].append(("clear", tuple(map(int, w[1:5])), None, None))
        elif w[0] in ("image", "over") and cur and len(w) == 6:
            cur[1].append((w[0], w[1], tuple(map(int, w[2:6])), None))
        elif w[0] == "erase" and cur and 7 <= len(w) <= 9 and w[5] in ("light", "dark"):
            cur[1].append(("erase", tuple(map(int, w[1:5])), w[5],
                           (float(w[6]), int(w[7]) if len(w) > 7 else 1, w[8] if len(w) > 8 else "hv")))
        elif w[0] == "glow" and cur and len(w) == 9:
            cur[1].append(("glow", tuple(map(int, w[1:5])), tuple(map(int, w[5:9])), None))
        elif w[0] == "from" and cur and len(w) == 5 and w[1] in ("us", "cn") and w[3] == "as":
            cur[1].append(("from", w[1], w[2], w[4]))
        elif w[0] == "patch" and cur and len(w) in (8, 9):
            cur[1].append(("patch", tuple(map(int, w[1:5])), tuple(map(int, w[5:8])), order(w, 8, path, n)))
        elif w[0] == "base" and cur and len(w) == 2 and w[1] == "cn":
            cur[1].append(("base", None, None, None))
        elif w[0] == "unletter" and cur and len(w) == 6 and len(w[5]) == 6:
            cur[1].append(("unletter", tuple(map(int, w[1:5])), tuple(int(w[5][k:k + 2], 16) for k in (0, 2, 4)), None))
        elif w[0] in ("column", "row") and cur and len(w) in (7, 8):
            cur[1].append((w[0], tuple(map(int, w[1:5])), tuple(map(int, w[5:7])), order(w, 7, path, n)))
        elif w[0] == "letters" and cur and len(w) in (7, 8):
            cur[1].append(("letters", tuple(map(int, w[1:5])), tuple(map(int, w[5:7])), int(w[7]) if len(w) == 8 else None))
        elif w[0] in ("mono", "grey") and cur and len(w) == 11:
            cur[1].append((w[0], w[1], tuple(map(int, w[2:6])), tuple(map(int, w[6:11]))))
        elif w[0] == "piece" and cur and len(w) in (9, 10):
            how = w[9] if len(w) == 10 else "left"
            if how not in ("left", "center", "fit", "copy"):
                raise ValueError(f"{path}:{n}: unknown placement {how!r}")
            cur[1].append(("piece", tuple(map(int, w[1:5])), tuple(map(int, w[5:9])), how))
        else:
            raise ValueError(f"{path}:{n}: cannot read {line!r}")
    return sections


def ops_for(rel, sections):
    rel = rel.replace("\\", "/").lower()
    return [op for pat, ops in sections if fnmatch.fnmatch(rel, pat.lower()) for op in ops]


def has_under(prefix, sections):
    """True when a section's glob names something inside `prefix` (an archive path)"""
    parts = prefix.replace("\\", "/").lower().split("/")
    for pat, _ in sections:
        pp = pat.lower().split("/")
        if len(pp) > len(parts) and all(fnmatch.fnmatch(a, b) for a, b in zip(parts, pp)):
            return True
    return False


def build(rel, us_b, cn_b, table=TABLE, load=None):
    """The US texture with the patch's pieces and our labels, or None if the table has nothing for this file.
    cn_b may be None when the file's lines only clear or place our own labels. load(kind, path) returns another
    file's bytes ("us": the US game's, "cn": the patch's; a path may go into archives) for `from` lines."""
    ops = ops_for(rel, read_table(table) if isinstance(table, str) else table)
    if not ops:
        return None
    us = Dds(us_b)
    cn = Dds(cn_b) if cn_b is not None else None
    us.dirty = set()
    orig, srcs = Dds(us_b), {}
    for kind, a, b, how in ops:
        if kind == "from":
            if load is None:
                raise ValueError(f"{rel}: a `from` line needs the other files")
            srcs[how] = Dds(load(a, b))
        elif kind == "patch":
            patch(us, orig, a, b[0], b[1], b[2], how)
        elif kind == "column":
            column(us, orig, a, b[0], b[1], how)
        elif kind == "row":
            row(us, orig, a, b[0], b[1], how)
        elif kind == "letters":
            if cn is None:
                raise ValueError(f"{rel}: `letters` needs the CN picture")
            letters(us, cn, a, b[0], b[1], how)
        elif kind == "base":
            # start from the patch's picture as it is (its photo stays bit for bit; only what is drawn on it changes)
            if cn is None or len(cn.data) != len(us.data) or cn.fmt != us.fmt:
                raise ValueError(f"{rel}: `base cn` needs a CN picture of the same size and format")
            us = Dds(bytes(cn.data))
            us.dirty = set()
        elif kind == "unletter":
            unletter(us, orig, a, b)
        elif kind in ("mono", "grey"):
            mono(us, srcs[a], b, how[0:4], how[4], kind == "grey")
        elif kind == "clear":
            clear(us, a)
        elif kind == "glow":
            glow(us, a, b)
        elif kind == "image":
            image(us, a, b)
        elif kind == "over":
            image(us, a, b, keep=True)
        elif kind == "erase":
            erase(us, a, b, *how)
        else:
            piece(us, cn, a, b, how)
    us.flush()
    return bytes(us.data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--us", required=True)
    ap.add_argument("--cn", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rel", help="the path under USRDIR the table matches (default: from --us)")
    ap.add_argument("--table", default=TABLE)
    a = ap.parse_args()
    rel = a.rel or a.us.replace("\\", "/").split("/USRDIR/", 1)[-1]
    out = build(rel, open(a.us, "rb").read(), open(a.cn, "rb").read(), a.table)
    if out is None:
        print(f"{rel}: not in {a.table}")
        return 1
    with open(a.out + ".tmp", "wb") as f:
        f.write(out)
    os.replace(a.out + ".tmp", a.out)
    print(f"{a.out}: written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
