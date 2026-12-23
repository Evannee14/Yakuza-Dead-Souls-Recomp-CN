"""Contact sheet of CN font cells next to reference renderings: cellsheet.py <cn font.par> <out.png> <code[=char]> ...
Each tile: the CN cell (stretched back to square) and, if =char given, that char in several fonts."""
import os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fontpage
par, outp = sys.argv[1:3]
items = sys.argv[3:]
FONTS = [ImageFont.truetype(p, 56) for p in (r"C:\Windows\Fonts\NotoSerifSC-VF.ttf", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\msyh.ttc")]
pages = {}
def cell(code):
    lead, trail = code >> 8, code & 0xFF
    for p in pages_list:
        if lead in (int(p[:2], 16), int(p[2:], 16)):
            if p not in pages:
                w, h, g = fontpage.page(par, f"zenkaku{p}.dds"); pages[p] = np.frombuffer(bytes(g), np.uint8).reshape(h, w)
            half = 0 if lead == int(p[:2], 16) else 1
            r, c = divmod(trail - 0x40, 16)
            return pages[p][half*256 + r*21: half*256 + r*21 + 21, c*32:(c+1)*32]
pages_list = ["8182", "8384", "8788", "898a", "8b8c", "8d8e", "8f90", "9192", "9394", "9596", "9798", "999a", "9b9c",
              "9d9e", "9fe0", "e1e2", "e3e4", "e5e6", "e7e8", "e9ea", "edee"]
T = 64
cols = 6
rows = (len(items) + cols - 1) // cols
sheet = Image.new("L", (cols * T * 4, rows * (T + 14)), 0)
d = ImageDraw.Draw(sheet)
for k, it in enumerate(items):
    code, _, ch = it.partition("=")
    x0, y0 = (k % cols) * T * 4, (k // cols) * (T + 14)
    c = cell(int(code, 16))
    sheet.paste(Image.fromarray(c).resize((T, T), Image.NEAREST), (x0, y0))
    for j, f in enumerate(FONTS if ch else []):
        d.text((x0 + T * (j + 1) + 4, y0), ch, fill=255, font=f)
    d.text((x0, y0 + T), code, fill=180)
sheet.save(outp)
