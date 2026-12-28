"""The Chinese patch's font as a character table: Chinese text <-> the Shift-JIS codes its font.par draws them with.

The CN patch (by 美希命, used with permission) keeps the Japanese font's layout and redraws some slots with
Simplified characters Shift-JIS lacks; common characters keep their JIS codes. The tables, in
translation/cn/font/:

- cnfont.tsv   what fontmap.py recognized in every cell (code, redrawn 0/1, char, score, ...): a guess per cell
- checked.tsv  code<TAB>char, encodings checked by eye (charsheet.py: the CN cell above the intended character)
- fixes.tsv    code<TAB>char, corrections where the recognition was wrong

Encoding prefers checked.tsv and fixes.tsv, then a kept JIS slot, then the best redrawn slot. Punctuation, kana and
full-width forms keep their JIS codes. enc(text) -> bytes (KeyError when the font has no such character).
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.normpath(os.path.join(HERE, "..", "..", "translation", "cn", "font"))

_map = {}        # char -> (code bytes, score, how)
_code = {}       # code bytes -> char (decoding)
CHECKED = set()  # characters whose encoding was checked by eye
KEPT = set()     # codes whose cell still draws the JIS character (the CN patch did not redraw it)


def _rows(name):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return
    for line in open(p, encoding="utf-8"):
        line = line.rstrip("\n")
        if line and not line.startswith("#"):
            yield line.split("\t")


def _load():
    best = {}
    for r in _rows("cnfont.tsv"):
        code, changed, ch, score = r[0], r[1], r[2], float(r[3] or 0)
        if changed == "0":
            KEPT.add(bytes.fromhex(code))
        _code[bytes.fromhex(code)] = ch or (r[6] if len(r) > 6 else "")
        if not ch:
            continue
        key = (0 if changed == "0" else 1, -score)
        if ch not in best or key < best[ch][0]:
            best[ch] = (key, bytes.fromhex(code), score, "kept" if changed == "0" else "redrawn")
    for ch, (_, b, s, how) in best.items():
        _map[ch] = (b, s, how)
    for name in ("checked.tsv", "fixes.tsv"):
        for code, ch in (r[:2] for r in _rows(name)):
            b = bytes.fromhex(code)
            if ch not in CHECKED:      # a character drawn in two cells: the first checked code encodes it
                _map[ch] = (b, 1.0, "checked")
            old = _code.get(b)
            if name == "fixes.tsv" and old and old != ch:
                # a slot flagged unchanged that was redrawn (9ad4 is 节, not the JIS 墻): its old reading draws
                # nothing anywhere, so it must not encode
                KEPT.discard(b)
                if old in _map and _map[old][0] == b and old not in CHECKED:
                    del _map[old]
            _code[b] = ch
            CHECKED.add(ch)


_load()

FULLWIDTH = {" ": "\u3000"}


def _kept_jis(c):
    """c's own Shift-JIS code, when the CN font still draws c there"""
    try:
        b = c.encode("cp932")
    except UnicodeEncodeError:
        return None
    return b if b in KEPT else None


def known(c):
    """the font draws c where enc puts it: checked by eye, a kept JIS glyph, or ASCII"""
    return c.isascii() or c in CHECKED or _kept_jis(FULLWIDTH.get(c, c)) is not None


def _jis_symbol(c):
    """punctuation, kana and full-width forms keep their JIS codes in the CN font"""
    if "\u4e00" <= c <= "\u9fff":
        return None
    try:
        b = c.encode("cp932")
    except UnicodeEncodeError:
        return None
    return b if len(b) == 2 else None


def enc(text, report=None):
    """Chinese text (ASCII passes through: tags such as <Sign:D>, %d, \\n) -> CN-font Shift-JIS bytes.
    {xxxx} (4 hex digits) is a raw font code, for text taken as it is from the CN patch."""
    out = bytearray()
    i = 0
    while i < len(text):
        c = text[i]
        i += 1
        if c == "{" and len(text) >= i + 5 and text[i + 4] == "}" and all(x in "0123456789abcdef" for x in text[i:i + 4]):
            out += bytes.fromhex(text[i:i + 4])
            i += 5
            continue
        if c.isascii():
            out += c.encode()
            continue
        c = FULLWIDTH.get(c, c)
        if c in _map and _map[c][2] == "checked":
            b = _map[c][0]
        else:
            b = _jis_symbol(c) or _kept_jis(c)
            if b is None:
                if c not in _map:
                    raise KeyError(f"the CN font has no {c!r} (in {text!r})")
                b = _map[c][0]
        if report is not None:
            report.append((c, b.hex()))
        out += b
    return bytes(out)


def dec(b):
    """CN-font Shift-JIS bytes -> text ('?' for an unknown code)."""
    out, i = [], 0
    while i < len(b):
        c = b[i]
        if (0x81 <= c <= 0x9F or 0xE0 <= c <= 0xFC) and i + 1 < len(b):
            out.append(_code.get(b[i:i + 2]) or "?")
            i += 2
        else:
            out.append(chr(c))
            i += 1
    return "".join(out)
