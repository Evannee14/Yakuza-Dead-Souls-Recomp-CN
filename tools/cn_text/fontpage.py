"""Decode font.par glyph pages (DDS DXT5 or DXT3, 512x512) to grayscale (the alpha channel; else luminance).
Usage as a module: page(par_path, entry) -> (w, h, bytes); or python -I fontpage.py <font.par> <entry> <out.png>"""
import struct, sys, zlib, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # tools/cn_merge.py
import cn_merge as m

def dxt5_alpha(b, w, h):
    out = bytearray(w * h)
    o = 128
    for by in range(0, h, 4):
        for bx in range(0, w, 4):
            a0, a1 = b[o], b[o + 1]
            bits = int.from_bytes(b[o + 2:o + 8], "little")
            if a0 > a1: pal = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
            else: pal = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
            for i in range(16):
                out[(by + i // 4) * w + bx + i % 4] = pal[(bits >> (3 * i)) & 7]
            o += 16
    return out

def dxt3_alpha(b, w, h):
    out = bytearray(w * h)
    o = 128
    for by in range(0, h, 4):
        for bx in range(0, w, 4):
            bits = int.from_bytes(b[o:o + 8], "little")
            for i in range(16):
                out[(by + i // 4) * w + bx + i % 4] = ((bits >> (4 * i)) & 15) * 17
            o += 16
    return out

_cache = {}
def page(par, entry):
    k = (par, entry)
    if k not in _cache:
        P = _cache.get(par) or m.Par(open(par, "rb").read()); _cache[par] = P
        b = P.plain(P.paths()[entry])
        h, w = struct.unpack("<II", b[12:20])
        dec = dxt3_alpha if b[84:88] == b"DXT3" else dxt5_alpha
        _cache[k] = (w, h, dec(b, w, h))
    return _cache[k]

def png(path, w, h, g):
    rows = b"".join(b"\0" + bytes(g[y * w:(y + 1) * w]) for y in range(h))
    def ch(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + ch(b"IDAT", zlib.compress(rows)) + ch(b"IEND", b""))

if __name__ == "__main__":
    w, h, g = page(sys.argv[1], sys.argv[2]); png(sys.argv[3], w, h, g)
