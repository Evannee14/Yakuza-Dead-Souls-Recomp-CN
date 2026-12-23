#!/usr/bin/env python3
"""Chinese edition: build the translation layer for the US game (BLUS30826) from the Chinese patch, which is
made for the Japanese release (BLJM60316 1.08).

The patch replaces whole files of the Japanese game. The US release changed most of the same files for its
English text, so the patch's files cannot simply be laid over the US game. Instead, file by file:

  - a .par archive (PARC) is merged ENTRY BY ENTRY, recursively into nested archives: the US archive is
    kept, and every entry the patch changed (its bytes differ from the Japanese game's) is replaced by the
    patch's. Entries the patch did not change stay as the US has them (the US's own changes survive).
  - any other file the patch changed is taken whole from the patch when the US left it as the Japanese
    game has it. When the US changed it too (its own text tables, scenario.bin), the patch's Japanese-made
    file may not fit the US program: it is left out unless --take-us-changed names it (or 'all').
  - a file the patch did not change (same bytes as the Japanese game's) is left out.
  - two kinds of US-changed files are merged anyway: the street-name table (by group and id) and the
    textures translation/cn/art/pieces.txt names (cn_art.py: the patch's pieces into the US layout).

  python -I tools/cn_merge.py --us <US USRDIR> --jp <JP disc USRDIR> [--jp <JP update USRDIR> ...]
                              --cn <CN patch USRDIR> --out <translation dir> [--report <file>]
                              [--take-us-changed <USRDIR path | all> ...]

--jp is given once per layer, lowest first (the disc, then updates 1.01 ... 1.08): a later layer's file wins.
Only the files the patch has are needed in each folder. The result is <out>/USRDIR/..., read by the engine
through PS3_TRANSLATION_DIR (engine/runtime/ppu/ppu_fs_loose_mods.h). EBOOT.BIN is never taken (the port
runs the US program; its text is a separate step).

PARC (big-endian): "PARC", u8 platform, u8 endian, 0, 0; u32 version; u32 0; u32 folder_count,
folder_offset, file_count, file_offset; then the names (64 bytes each, folders then files), the folder
entries (32 bytes: subfolder count, first subfolder, file count, first file, attributes, ...) and the file
entries (32 bytes: flags [0x80000000 = SLLZ-compressed], size, stored size, offset, attributes, offset high
word, u64 time). Data starts at the first 0x800 boundary after the tables; each entry follows the last and
moves to the next 0x800 boundary when it would cross one, or when it started on one in the archive read
(the original packers align some entries that would not cross); the archive is padded to 0x800. Every
original archive of the game and the patch reads and writes back byte-identical with this (--selftest).
"""
import argparse, hashlib, os, struct, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cn_art  # noqa: E402

ART = cn_art.read_table(cn_art.TABLE)

ALIGN = 0x800


# ---- SLLZ (version 1) ----------------------------------------------------------------------------

def sllz_decompress(d):
    """SLLZ v1: LZ77 with 8 flags per byte (MSB first; 1 = a 2-byte little-endian reference, distance
    1 + (v >> 4), length 3 + (v & 15)). The next flag byte is read as soon as the current one runs out,
    before the 8th item's payload."""
    if d[:4] != b"SLLZ":
        raise ValueError("not SLLZ")
    fmt = "<" if d[4] == 0 else ">"
    if d[5] != 1:
        raise ValueError(f"SLLZ version {d[5]} not supported")
    hsize = struct.unpack(fmt + "H", d[6:8])[0]
    dsize = struct.unpack(fmt + "I", d[8:12])[0]
    out = bytearray()
    i = hsize
    flag = d[i]; i += 1
    left = 8
    while len(out) < dsize:
        bit = flag & 0x80
        flag = (flag << 1) & 0xFF
        left -= 1
        if left == 0:
            flag = d[i] if i < len(d) else 0; i += 1
            left = 8
        if bit:
            v = d[i] | (d[i + 1] << 8); i += 2
            s = len(out) - (1 + (v >> 4))
            if s < 0:
                raise ValueError("SLLZ reference before the start")
            for k in range(3 + (v & 0xF)):
                out.append(out[s + k])
        else:
            out.append(d[i]); i += 1
    del out[dsize:]
    return bytes(out)


# ---- PARC -------------------------------------------------------------------------------------------

class Par:
    """A PARC archive kept as its tables plus one body per file entry; write() lays the data out again."""

    def __init__(self, d):
        if d[:4] != b"PARC":
            raise ValueError("not PARC")
        self.head = d[:0x10]
        nfo, ofo, nfi, ofi = struct.unpack(">IIII", d[0x10:0x20])
        self.nfo, self.ofo, self.nfi, self.ofi = nfo, ofo, nfi, ofi
        self.tables = bytearray(d[0x20:ofi + 32 * nfi])      # names + folder entries + file entries
        self.names = [d[0x20 + 64 * k:0x20 + 64 * (k + 1)].split(b"\0")[0].decode("latin-1") for k in range(nfo + nfi)]
        self.folders = [struct.unpack(">IIII", d[ofo + 32 * k:ofo + 32 * k + 16]) for k in range(nfo)]
        self.entries = []   # [flags, size, stored, offset] per file
        self.bodies = []    # stored bytes per file
        for k in range(nfi):
            flags, size, stored, off, _attr, offhi = struct.unpack(">IIIIII", d[ofi + 32 * k:ofi + 32 * k + 24])
            off |= offhi << 32
            self.entries.append([flags, size, stored, off])
            self.bodies.append(d[off:off + (stored if flags & 0x80000000 else size)])

    def paths(self):
        """{lower-case path inside the archive: file index}"""
        out = {}

        def walk(fi, prefix):
            nsub, fsub, nfile, ffile = self.folders[fi]
            for j in range(ffile, ffile + nfile):
                out[(prefix + self.names[self.nfo + j]).lower()] = j
            for s in range(fsub, fsub + nsub):
                walk(s, prefix + self.names[s] + "/")

        if self.nfo:
            walk(0, "")
        return out

    def plain(self, j):
        """File j's bytes, decompressed."""
        b = self.bodies[j]
        return sllz_decompress(b) if self.entries[j][0] & 0x80000000 else b

    def set_body(self, j, stored, flags, size):
        self.entries[j][0] = flags
        self.entries[j][1] = size
        self.entries[j][2] = len(stored)
        self.bodies[j] = stored

    def write(self):
        t = bytearray(self.tables)
        end = 0x20 + len(t)
        pos = (end + ALIGN - 1) // ALIGN * ALIGN
        # lay the data out in the original order of the offsets (the order the archive had)
        order = sorted(range(self.nfi), key=lambda j: self.entries[j][3])
        offs = {}
        for j in order:
            n = len(self.bodies[j])
            # an entry that started on a 0x800 boundary stays on one (the original packers align some
            # entries that would not cross one), and none crosses a boundary unless it starts on one
            if self.entries[j][3] % ALIGN == 0 or (n and (pos % ALIGN) + n > ALIGN):
                pos = (pos + ALIGN - 1) // ALIGN * ALIGN
            offs[j] = pos
            pos += n
        total = (pos + ALIGN - 1) // ALIGN * ALIGN
        out = bytearray(total)
        out[:0x10] = self.head
        out[0x10:0x20] = struct.pack(">IIII", self.nfo, self.ofo, self.nfi, self.ofi)
        out[0x20:end] = t
        for j in range(self.nfi):
            e = self.ofi + 32 * j
            flags, size, stored, _ = self.entries[j]
            if flags & 0x80000000 == 0:
                stored = size = len(self.bodies[j])
            o = offs[j]
            out[e:e + 16] = struct.pack(">IIII", flags, size, stored, o & 0xFFFFFFFF)
            out[e + 20:e + 24] = struct.pack(">I", o >> 32)
            out[o:o + len(self.bodies[j])] = self.bodies[j]
        return bytes(out)


def nested(par, j):
    """File j of `par` as a Par when it is one (compressed or not), else None."""
    if not par.names[par.nfo + j].lower().endswith(".par"):
        return None
    try:
        b = par.plain(j)
    except ValueError:
        return None
    return Par(b) if b[:4] == b"PARC" else None


def merge_par(us, jp, cn, where, stats):
    """Merge into `us` (a Par) the entries `cn` changed against `jp`. Returns True when `us` changed."""
    pu, pj, pc = us.paths(), jp.paths(), cn.paths()
    changed = False
    for path, ju in pu.items():
        if path not in pj or path not in pc:
            stats["us-only entry"] += 1
            continue
        jj, jc = pj[path], pc[path]
        if jp.bodies[jj] == cn.bodies[jc]:
            stats["kept (CN unchanged)"] += 1
            continue
        nu, nj, nc = nested(us, ju), nested(jp, jj), nested(cn, jc)
        if nu and nj and nc:
            if merge_par(nu, nj, nc, f"{where}/{path}", stats):
                # a rebuilt nested archive is stored uncompressed
                us.set_body(ju, nu.write(), 0, 0)
                changed = True
            continue
        fl, size, _, _ = cn.entries[jc]
        us.set_body(ju, cn.bodies[jc], fl, size)
        stats["taken from CN"] += 1
        changed = True
    for path in pc:
        if path not in pu:
            stats["CN entry the US lacks (left out)"] += 1
            if stats["CN entry the US lacks (left out)"] <= 20:
                print(f"  note: {where}/{path}: the US archive has no such entry, left out", file=sys.stderr)
    return changed


# ---- STID string tables (data/stage/flag_data/street_name.dat) ------------------------------------
# Groups, one after another: u16 (little-endian) file offset of the next group, the group's name
# ("STID_ST_KAMURO") with a NUL, then entries [u8 id][u8 length][text][NUL], then ff ff. The US and the
# Japanese files have the same groups and ids (the US text differs); the patch rebuilt the Japanese one.

def stid_read(d):
    groups, o = [], 0
    while o < len(d):
        nxt = struct.unpack_from("<H", d, o)[0]
        e = d.index(b"\0", o + 2)
        name, o, items = d[o + 2:e], e + 1, []
        while d[o:o + 2] != b"\xff\xff":
            n = d[o + 1]
            if d[o + 2 + n] != 0:
                raise ValueError(f"STID entry at {o:#x}: no NUL after its text")
            items.append([d[o], d[o + 2:o + 2 + n]])
            o += 3 + n
        o += 2
        if nxt != o and nxt != 0:
            raise ValueError(f"STID group {name!r}: next-group offset {nxt:#x}, ends at {o:#x}")
        groups.append([name, items, nxt])
    return groups


def stid_write(groups):
    out = bytearray()
    for name, items, nxt in groups:
        start = len(out)
        out += b"\0\0" + name + b"\0"
        for i, t in items:
            if len(t) > 255:
                raise ValueError(f"STID {name!r} {i}: text over 255 bytes")
            out += bytes((i, len(t))) + t + b"\0"
        out += b"\xff\xff"
        struct.pack_into("<H", out, start, len(out) if nxt else 0)
    return bytes(out)


def merge_stid(us_b, jp_b, cn_b, stats):
    us, jp, cn = stid_read(us_b), stid_read(jp_b), stid_read(cn_b)
    jpd = {(g[0], i): t for g in jp for i, t in g[1]}
    cnd = {(g[0], i): t for g in cn for i, t in g[1]}
    for name, items, _ in us:
        for it in items:
            k = (name, it[0])
            if k in cnd and cnd[k] != jpd.get(k):
                it[1] = cnd[k]
                stats["taken from CN"] += 1
            else:
                stats["kept (US)"] += 1
    return stid_write(us)


STID_FILES = {"data/stage/flag_data/street_name.dat"}


def find_ci(root, rel):
    cur = root
    for part in rel.split("/"):
        if not os.path.isdir(cur):
            return None
        m = [x for x in os.listdir(cur) if x.lower() == part.lower()]
        if not m:
            return None
        cur = os.path.join(cur, m[0])
    return cur if os.path.isfile(cur) else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--us", required=True)
    ap.add_argument("--jp", required=True, action="append")
    ap.add_argument("--cn", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--take-us-changed", action="append", default=[])
    a = ap.parse_args()

    from collections import Counter
    stats = Counter()
    lines = []
    files = []
    for r, _, fs in os.walk(a.cn):
        for f in fs:
            files.append(os.path.relpath(os.path.join(r, f), a.cn).replace("\\", "/"))
    for rel in sorted(files, key=str.lower):
        if rel.lower().startswith("eboot"):
            lines.append(f"skip     {rel} (the port runs the US program)")
            continue
        cn_p = os.path.join(a.cn, rel)
        jp_p = None
        for layer in a.jp:
            jp_p = find_ci(layer, rel) or jp_p
        us_p = find_ci(a.us, rel)
        if us_p is None:
            lines.append(f"skip     {rel} (the US game has no such file)")
            continue
        cn_b = open(cn_p, "rb").read()
        jp_b = open(jp_p, "rb").read() if jp_p else None
        if jp_b == cn_b:
            lines.append(f"same     {rel} (the patch did not change it)")
            continue
        us_b = open(us_p, "rb").read()
        if rel.lower() in STID_FILES and jp_b and jp_b != us_b:
            s = Counter()
            data = merge_stid(us_b, jp_b, cn_b, s)
            how = "merged string table: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        elif rel.lower().endswith(".dds") and jp_b and jp_b != us_b and cn_art.ops_for(rel, ART):
            data = cn_art.build(rel, us_b, cn_b)
            how = "the patch's pieces put into the US texture (translation/cn/art/pieces.txt)"
        elif jp_b == us_b or jp_b is None or cn_b[:4] != b"PARC" or us_b[:4] != b"PARC":
            if jp_b != us_b and not ({"all", rel.lower()} & {x.lower() for x in a.take_us_changed}):
                lines.append(f"left out {rel} (the US changed this file too; --take-us-changed to use it)")
                continue
            data, how = cn_b, "whole" + ("" if jp_b == us_b else " (the US changed this file too)")
        else:
            s = Counter()
            us_par = Par(us_b)
            merge_par(us_par, Par(jp_b), Par(cn_b), rel, s)
            stats.update(s)
            data = us_par.write()
            how = "merged: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        dst = os.path.join(a.out, "USRDIR", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst + ".tmp", "wb") as f:
            f.write(data)
        os.replace(dst + ".tmp", dst)
        lines.append(f"write    {rel}: {how}")
    print("\n".join(lines))
    print("entries:", dict(stats))
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def selftest(path):
    """Read an archive and write it back: must be byte-identical."""
    d = open(path, "rb").read()
    w = Par(d).write()
    return w == d, hashlib.sha1(d).hexdigest()[:10], hashlib.sha1(w).hexdigest()[:10]


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        for p in sys.argv[2:]:
            print(p, *selftest(p))
    else:
        main()
