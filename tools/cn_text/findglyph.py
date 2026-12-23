"""Rank every CN font cell against rendered characters: findglyph.py <cn font.par> <chars> [top]
Prints, per character, the best cells (code, score). Check the winners by eye (cellsheet.py)."""
import os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fontpage
par, chars = sys.argv[1], sys.argv[2]
top = int(sys.argv[3]) if len(sys.argv) > 3 else 5
sys.stdout.reconfigure(encoding='utf-8')
PAGES = ["8182", "8384", "8788", "898a", "8b8c", "8d8e", "8f90", "9192", "9394", "9596", "9798", "999a", "9b9c",
         "9d9e", "9fe0", "e1e2", "e3e4", "e5e6", "e7e8", "e9ea", "edee"]
N = 32
def norm(img):
    a = img.astype(np.float32); ys, xs = np.nonzero(a > 64)
    if len(ys) == 0: return None
    a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]; hh, ww = a.shape; s = (N - 2) / max(hh, ww)
    im = Image.fromarray(a.astype(np.uint8)).resize((max(1, round(ww * s)), max(1, round(hh * s))), Image.BILINEAR)
    c = np.zeros((N, N), np.float32); oy, ox = (N - im.size[1]) // 2, (N - im.size[0]) // 2
    c[oy:oy + im.size[1], ox:ox + im.size[0]] = np.asarray(im, np.float32)
    v = c.ravel() - c.mean(); n = np.linalg.norm(v); return v / n if n else None
codes, V = [], []
for p in PAGES:
    w, h, g = fontpage.page(par, f"zenkaku{p}.dds"); a = np.frombuffer(bytes(g), np.uint8).reshape(h, w)
    for half in range(2):
        lead = int(p[2 * half:2 * half + 2], 16)
        for trail in range(0x40, 0xFD):
            if trail == 0x7F: continue
            r, c = divmod(trail - 0x40, 16); y = half * 256 + r * 21
            v = norm(np.asarray(Image.fromarray(a[y:y + 21, c * 32:(c + 1) * 32]).resize((32, 32), Image.BILINEAR)))
            if v is not None: codes.append((lead << 8) | trail); V.append(v)
V = np.stack(V)
FONTS = [ImageFont.truetype(f, 72) for f in (r"C:\Windows\Fonts\NotoSerifSC-VF.ttf", r"C:\Windows\Fonts\STSONG.TTF", r"C:\Windows\Fonts\simhei.ttf")]
for ch in chars:
    best = np.full(len(codes), -1.0)
    for f in FONTS:
        im = Image.new("L", (96, 96), 0); ImageDraw.Draw(im).text((8, 8), ch, fill=255, font=f)
        v = norm(np.asarray(im))
        if v is not None: best = np.maximum(best, V @ v)
    o = np.argsort(-best)[:top]
    print(ch, ' '.join(f'{codes[i]:04x}:{best[i]:.3f}' for i in o))
