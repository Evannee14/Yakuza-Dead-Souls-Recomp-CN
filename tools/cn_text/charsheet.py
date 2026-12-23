"""Grid of CN font cells for checking: charsheet.py <cn font.par> <chars file> <out prefix> [per sheet]
Each tile: the cell as encoded by cnfont.py (top) and the intended char rendered in SimHei (bottom), so a mismatch
shows at a glance. One PNG per <per sheet> characters (default 120, 12 columns)."""
import os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fontpage
from cnfont import enc
par, chars_f, outp = sys.argv[1:4]
per = int(sys.argv[4]) if len(sys.argv) > 4 else 120
chars = [c for c in open(chars_f, encoding='utf-8').read() if not c.isspace()]
PAGES = ["8182", "8384", "8788", "898a", "8b8c", "8d8e", "8f90", "9192", "9394", "9596", "9798", "999a", "9b9c",
         "9d9e", "9fe0", "e1e2", "e3e4", "e5e6", "e7e8", "e9ea", "edee"]
def cell(code):
    lead, trail = code >> 8, code & 0xFF
    for p in PAGES:
        l1, l2 = int(p[:2], 16), int(p[2:], 16)
        if lead in (l1, l2):
            w, h, g = fontpage.page(par, f"zenkaku{p}.dds")
            a = np.frombuffer(bytes(g), np.uint8).reshape(h, w)
            r, c = divmod(trail - 0x40, 16); y = (0 if lead == l1 else 256) + r * 21
            return a[y:y + 21, c * 32:(c + 1) * 32]
    return np.zeros((21, 32), np.uint8)
F = ImageFont.truetype(r"C:\Windows\Fonts\simhei.ttf", 40)
T, COLS = 56, 12
for s in range(0, len(chars), per):
    part = chars[s:s + per]
    rows = (len(part) + COLS - 1) // COLS
    im = Image.new("L", (COLS * T, rows * (2 * T + 4)), 0); d = ImageDraw.Draw(im)
    for k, ch in enumerate(part):
        x, y = (k % COLS) * T, (k // COLS) * (2 * T + 4)
        code = int.from_bytes(enc(ch), 'big')
        im.paste(Image.fromarray(cell(code)).resize((T - 4, T - 4), Image.BILINEAR), (x, y))
        d.text((x + 6, y + T), ch, fill=150, font=F)
    im.save(f"{outp}{s // per:02d}.png")
print(len(chars), "characters")
