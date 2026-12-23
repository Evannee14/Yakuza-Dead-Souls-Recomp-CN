"""Read the CN patch (by 美希命)'s character table out of its font: which Shift-JIS code draws which Chinese character.

The CN font.par keeps the JP layout (zenkaku<L1><L2>.dds: 512x512, lead bytes L1 then L2, 16 x 12 cells of 32 x
21 px each (glyphs squashed to ~2/3 height), trail bytes 0x40..0xFC in order, 0x7F's cell blank). The translators redrew some cells with Simplified
characters JIS X 0208 lacks. Here: a cell that differs from the JP font's is matched against GB2312 (and a few
extra) characters rendered with Song-style fonts, by normalised correlation of the ink, scaled to its bounding box.
Unchanged kanji cells, whose character is known, measure the accuracy.

Writes <out>.tsv: code (hex), changed (0/1), recognized char, score, 2nd best, 2nd score, JP char,
similarity of the CN cell to the JP font's cell at the same code, the JP character's score.
Usage: <python with numpy + Pillow> -I fontmap.py <jp font.par> <cn font.par> [out prefix, default
translation/cn/font/cnfont]. Windows fonts: NotoSerifSC-VF, STSONG. A rerun changes guesses only: the encodings in
checked.tsv / fixes.tsv stay.
"""
import os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fontpage

jp_par, cn_par = sys.argv[1:3]
outp = sys.argv[3] if len(sys.argv) > 3 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "translation", "cn", "font", "cnfont")
PAGES = ["8182", "8384", "8788", "898a", "8b8c", "8d8e", "8f90", "9192", "9394", "9596", "9798", "999a", "9b9c",
         "9d9e", "9fe0", "e1e2", "e3e4", "e5e6", "e7e8", "e9ea", "edee"]
N = 32  # normalised glyph size


def cells(par, name):
    w, h, g = fontpage.page(par, f"zenkaku{name}.dds")
    a = np.frombuffer(bytes(g), np.uint8).reshape(h, w)
    out = {}
    for half in range(2):
        lead = int(name[2 * half:2 * half + 2], 16)
        for trail in range(0x40, 0xFD):
            r, c = divmod(trail - 0x40, 16)   # 0x7F keeps its (blank) cell
            if trail == 0x7F:
                continue
            # rows every 21 px, each lead byte's block starting at 0 / 256; glyphs are stored squashed to
            # about 2/3 of their height: the cell is stretched back to a square
            y0 = half * 256 + r * 21
            cell = a[y0:y0 + 21, c * 32:(c + 1) * 32]
            out[(lead << 8) | trail] = np.asarray(Image.fromarray(cell).resize((32, 32), Image.BILINEAR))
    return out


def norm(img):
    """ink -> N x N, bounding box scaled into the square keeping its aspect, centred; zero mean, unit norm."""
    a = img.astype(np.float32)
    ys, xs = np.nonzero(a > 64)
    if len(ys) == 0:
        return None
    a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    hh, ww = a.shape
    s = (N - 2) / max(hh, ww)
    im = Image.fromarray(a.astype(np.uint8)).resize((max(1, round(ww * s)), max(1, round(hh * s))), Image.BILINEAR)
    canvas = np.zeros((N, N), np.float32)
    oy, ox = (N - im.size[1]) // 2, (N - im.size[0]) // 2
    canvas[oy:oy + im.size[1], ox:ox + im.size[0]] = np.asarray(im, np.float32)
    v = canvas.ravel() - canvas.mean()
    n = np.linalg.norm(v)
    return v / n if n else None


def render(ch, font):
    im = Image.new("L", (96, 96), 0)
    ImageDraw.Draw(im).text((8, 8), ch, fill=255, font=font)
    return np.asarray(im)


# candidates: GB2312 hanzi + common full-width punctuation/Latin
cands = []
for hi in range(0xB0, 0xF8):
    for lo in range(0xA1, 0xFF):
        try:
            cands.append(bytes([hi, lo]).decode("gb2312"))
        except UnicodeDecodeError:
            pass
for hi in (0xA1, 0xA3):
    for lo in range(0xA1, 0xFF):
        try:
            cands.append(bytes([hi, lo]).decode("gb2312"))
        except UnicodeDecodeError:
            pass

FONTS = [ImageFont.truetype(p, 72) for p in (r"C:\Windows\Fonts\NotoSerifSC-VF.ttf", r"C:\Windows\Fonts\STSONG.TTF")]
try:
    FONTS[0].set_variation_by_axes([700])   # the game's font is a bold Mincho
except Exception:
    pass


def matrix(chars):
    vecs, owner = [], []
    for ch in chars:
        for f in FONTS:
            v = norm(render(ch, f))
            if v is not None:
                vecs.append(v); owner.append(ch)
    return np.stack(vecs), owner


jp_cells, cn_cells = {}, {}
for p in PAGES:
    jp_cells.update(cells(jp_par, p)); cn_cells.update(cells(cn_par, p))

M, owner = matrix(cands)
print(f"{len(cands)} candidates, {M.shape[0]} renderings", file=sys.stderr)


def best(v, mat, own):
    s = mat @ v
    order = np.argsort(-s)
    seen, res = set(), []
    for i in order:
        if own[i] in seen:
            continue
        seen.add(own[i]); res.append((own[i], float(s[i])))
        if len(res) == 2:
            break
    return res


rows = []
# every cell: best among the candidates plus its own JP character (rule below)
MARGIN = 0.04
GB_MIN = 0.45   # the JP kanji still plausibly drawn there
GB_OVERRIDE = 0.25   # unless a non-JIS character matches this much better


def in_gb(ch):
    try:
        ch.encode("gb2312"); return True
    except UnicodeEncodeError:
        return False


def is_kanji(ch):
    return "\u4e00" <= ch <= "\u9fff"


def in_jis(ch):
    try:
        return len(ch.encode("cp932")) == 2 or ch.isascii()
    except UnicodeEncodeError:
        return False


jp_chars = sorted({bytes([c >> 8, c & 0xFF]).decode("cp932", "ignore") for c in cn_cells} - {""} - set(cands))
JM, jown = matrix(jp_chars)
MM = np.concatenate([M, JM]); mown = owner + jown
codes = sorted(cn_cells)
V, keep = [], []
for code in codes:
    v = norm(cn_cells[code])
    V.append(v if v is not None else np.zeros(N * N, np.float32))
S = np.stack(V) @ MM.T
idx = {}
for i, ch in enumerate(mown):
    idx.setdefault(ch, []).append(i)
for r, code in enumerate(codes):
    try:
        jpch = bytes([code >> 8, code & 0xFF]).decode("cp932")
    except UnicodeDecodeError:
        jpch = ""
    s = S[r]
    vj = norm(jp_cells[code]) if code in jp_cells else None
    sim = float(vj @ V[r]) if vj is not None and V[r].any() else 0.0   # CN cell vs the JP font's cell
    if not s.any():
        rows.append((code, 0, "", 0, "", 0, jpch, sim, 0.0)); continue
    order = np.argsort(-s)
    seen, top = set(), []
    for i in order:
        if mown[i] in seen: continue
        seen.add(mown[i]); top.append((mown[i], float(s[i])))
        if len(top) == 2: break
    # the translators only redrew slots for characters Shift-JIS lacks: a slot is remapped when its best
    # match outside JIS beats the slot's own JP character by MARGIN
    sj = max((s[i] for i in idx.get(jpch, [])), default=-1.0)
    nj = [(c, v) for c, v in top if not in_jis(c)]
    if not nj:   # look further down for the best non-JIS candidate
        for i in order[:400]:
            if not in_jis(mown[i]): nj = [(mown[i], float(s[i]))]; break
    # and a kanji that is itself a Simplified character (GB2312) needed no redrawing
    if jpch and (not nj or nj[0][1] < sj + MARGIN or (is_kanji(jpch) and in_gb(jpch) and sj >= GB_MIN and nj[0][1] < sj + GB_OVERRIDE)):
        alt = top[0] if top[0][0] != jpch else top[1]
        rows.append((code, 0, jpch, float(sj), alt[0], alt[1], jpch, sim, float(sj)))
    else:
        c, v = nj[0] if nj else top[0]
        alt = top[0] if top[0][0] != c else top[1]
        rows.append((code, 1, c, v, alt[0], alt[1], jpch, sim, float(sj)))
# a character the translators added sits in one slot: where several slots claim it, the best keeps it and
# the others go back to their JP character
claim = {}
for k, r in enumerate(rows):
    if r[1] == 1: claim.setdefault(r[2], []).append(k)
for c, ks in claim.items():
    ks.sort(key=lambda k: -rows[k][3])
    for k in ks[1:]:
        r = rows[k]
        if r[6]: rows[k] = (r[0], 0, r[6], r[8], r[2], r[3], r[6], r[7], r[8])
with open(outp + ".tsv", "w", encoding="utf-8") as f:
    for r in rows:
        f.write(f"{r[0]:04x}\t{r[1]}\t{r[2]}\t{r[3]:.3f}\t{r[4]}\t{r[5]:.3f}\t{r[6]}\t{r[7]:.3f}\t{r[8]:.3f}\n")
print(f"changed cells: {sum(r[1] for r in rows)}", file=sys.stderr)
