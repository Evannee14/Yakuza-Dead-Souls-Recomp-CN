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
  - some US-changed files are merged anyway: the street-name table (by group and id), the mail table
    (mail by mail), the scenario script's scene titles, the tutorial goals, the column
    tables (minigame opponents, cabaret items: string columns row by row), the cabaret's string list
    and the textures translation/cn/art/pieces.txt names (cn_art.py: the patch's pieces into the US layout).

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
import argparse, difflib, hashlib, os, struct, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "cn_text"))
import cn_art  # noqa: E402
import cnfont  # noqa: E402

ART = cn_art.read_table(cn_art.TABLE)

# archive entries taken whole from the patch: the Japanese title screen (its layers and its own layout, which
# draws them; the US title is one picture of the English logo); the action prompt's layout (2026-12-26): the US
# words are pictograms in the texture's left half (x -66), the patch's are two characters centred in it, which the
# JP layout places 27 px further left (x -93, its only change); with the US layout the second character sat under
# the button icon
TAKE_CN = {"data/2d/cse.par/pjz_title.par", "data/2d/cse.par/pjz_title.csb", "data/2d/cse.par/pjz_action_btn.csb"}


def take_whole(full):
    """True for an archive entry taken whole from the patch's archive: the TAKE_CN list, and the karaoke
    minigame's lyric lines and song title cards (data/minigame/karaoke.par: 2d_*_ok_*.dds, artwork_back_*.dds).
    The US shows the lyrics in romaji and the titles and credits in English; the patch left the Japanese ones
    (same size and format; the minigame's timing files are the same in both releases)."""
    f = full.lower()
    if f in TAKE_CN:
        return True
    if not f.startswith("data/minigame/karaoke.par/") or not f.endswith(".dds"):
        return False
    n = f.rsplit("/", 1)[-1]
    return n.startswith("artwork_back_") or (n.startswith("2d_") and "_ok_" in n)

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
        full = f"{where}/{path}"
        art = cn_art.ops_for(full, ART)
        under = cn_art.has_under(full, ART)
        if path not in pj or path not in pc:
            stats["us-only entry"] += 1
            continue
        jj, jc = pj[path], pc[path]
        if take_whole(full) and not art:      # (--karaoke: Chinese lyric pictures are drawn instead)
            fl, size, _, _ = cn.entries[jc]
            us.set_body(ju, cn.bodies[jc], fl, size)
            stats["taken from CN (Japanese title screen, karaoke lyrics)"] += 1
            changed = True
            continue
        if layout_rows(full) and not art:
            # a US layout file with a few positions of our own (translation/cn/layout.tsv)
            us.set_body(ju, apply_layout(us.plain(ju), full), 0, 0)
            stats["US layout with our positions (layout.tsv)"] += 1
            changed = True
            continue
        # a table the patch left alone still takes our own lines (table_text.tsv: battleparam.bin's HUD words)
        same = jp.bodies[jj] == cn.bodies[jc] and not any(w.lower() == full.lower() for w, *_ in tsv(TABLE_TEXT))
        if same and not art and not under:
            if wants_extra(full) and apply_extra(us, ju, full, stats):
                changed = True
                continue
            stats["kept (CN unchanged)"] += 1
            continue
        nu, nj, nc = nested(us, ju), nested(jp, jj), nested(cn, jc)
        if nu and nj and nc:
            if merge_par(nu, nj, nc, full, stats):
                # a rebuilt nested archive is stored uncompressed
                us.set_body(ju, nu.write(), 0, 0)
                changed = True
            continue
        if same or art:
            # our own Chinese art drawn into the US texture (translation/cn/art/pieces.txt, `image` lines);
            # `piece` lines take from the patch's texture (the JP one where the patch left it alone)
            data = cn_art.build(full, us.plain(ju), cn.plain(jc), ART)
            if data is not None:
                us.set_body(ju, data, 0, 0)
                stats["drawn in Chinese (our art)"] += 1
                changed = True
            else:
                stats["kept (CN unchanged)"] += 1
            continue
        if path.lower().endswith("auth.bin"):
            # cutscene control data: the US file stays (the US release re-exported many cutscenes, with new
            # node ids the rest of the scene refers to); only its subtitle text becomes the patch's
            data = merge_auth(us.plain(ju), cn.plain(jc), full, stats)
            if data != us.plain(ju):
                us.set_body(ju, data, 0, 0)
                changed = True
            continue
        ub, jb = us.plain(ju), jp.plain(jj)
        if path.lower().endswith("dispose_string.bin") and ub != jb:
            data = merge_strlist(ub, jb, cn.plain(jc), stats, full)
            if data != ub:
                us.set_body(ju, data, 0, 0)
                changed = True
            continue
        if ub[:4] == TBL_MAGIC and jb[:4] == TBL_MAGIC and ub != jb:
            # a column table (items, abilities, tips ...): the US game values and rows stay, only text changes
            data = merge_tbl(ub, jb, cn.plain(jc), stats, full)
            if data != ub:
                us.set_body(ju, data, 0, 0)
                changed = True
            continue
        if full.lower() in msg_us():
            # a dialogue script whose logic the US changed (msg_us.txt): the US script with our Chinese
            data = merge_msg_us(us.plain(ju), full.lower())
            if data != us.plain(ju):
                us.set_body(ju, data, 0, 0)
                changed = True
            stats["dialogue kept from the US (our Chinese, msg_us.txt)"] += 1
            continue
        if "/pac/pac_" in full.lower():
            # a place's people and scenes (wdr.par/pac): the patch's file, with the US model numbers (pac_ids)
            cb = cn.plain(jc)
            data, n = pac_ids(ub, jb, cb)
            if n:
                us.set_body(ju, data, 0, 0)
                stats["pac: US model numbers"] += n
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


# ---- a place's people and scenes (wdr.par/pac/pac_*.bin) -------------------------------------------------
# u16 section count at 0; from 8, 16-byte records: u32 id, u32 start, u32 end, u16 size, u16 trailer size. After each
# section (at `end`) a trailer (0x4c bytes) holds, among others, character model numbers: indices into the model
# list (dispose_string.bin). The US dropped entry 1310 of that list, so it lowered every number above 1310 by one
# (and pointed 1310 itself at 1190); the patch's files (JP-made) kept the JP numbers, and the US game loaded the
# next model in the list (in the karaoke room Akiyama sang as Ryuji). 15 files, 247 numbers.

def pac_ids(ub, jb, cb):
    """the patch's pac file with every trailer word the US changed (and the patch did not) set to the US value
    -> (bytes, words changed)"""
    def recs(b):
        n = struct.unpack_from(">H", b, 0)[0]
        return {r[0]: r for r in (struct.unpack_from(">IIII", b, 8 + 16 * i) for i in range(n))}
    ru, rj, rc = recs(ub), recs(jb), recs(cb)
    out, n = bytearray(cb), 0
    for sid, r in rj.items():
        if sid not in ru or sid not in rc:
            continue
        fl = r[3] & 0xFFFF
        if ru[sid][3] & 0xFFFF != fl or rc[sid][3] & 0xFFFF != fl:
            continue
        ej, eu, ec = r[2], ru[sid][2], rc[sid][2]
        for o in range(0, fl - 3, 4):
            x, y, z = jb[ej + o:ej + o + 4], ub[eu + o:eu + o + 4], cb[ec + o:ec + o + 4]
            if x != y and z == x and len(y) == 4:
                out[ec + o:ec + o + 4] = y
                n += 1
    return bytes(out), n


# ---- dialogue scripts the US changed (msg_us.txt) ---------------------------------------------------
# A .msg (wdr.par/msg) is big-endian: 0x0e u16 name count, 0x10 u32 name table offset; tables from 0x14 (events;
# line rows of u16 byte length, u8 command count, u8, u32 text offset, u32 command offset); 16-byte command
# records (first byte 1..3) up to the strings (NUL-ended); then the name table (u32 offsets) and the names
# (speakers, keywords). Commands 01xx/02xx hold a position in their line at +6 (waits, the line's end), counted in
# characters (a double-byte character is one, CR LF is one). In Japan, Igita in Kamiyama's van linked the game to
# the mobile game 《如龙手机版》; the US script gives the downloaded items and hostess outfits instead, so the patch's
# file (made from the JP script) blocked them. These files keep the US script with our lines.
MSG_US = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translation", "cn",
                                       "msg_us.txt"))
_msg_us = None


def msg_us():
    """{archive entry (lower case): {line: text}} ("-" lines: an empty dict, the US file as it is)"""
    global _msg_us
    if _msg_us is None:
        _msg_us = {}
        for line in open(MSG_US, encoding="utf-8"):
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            d = _msg_us.setdefault(f[0].lower(), {})
            if f[1] != "-":
                d[f[1]] = f[2]
    return _msg_us


def _u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


def msg_layout(b):
    """-> (end of the tables, start of the strings, string pointer positions, name pointer positions)"""
    names_at, n_names = _u32(b, 0x10), struct.unpack_from(">H", b, 0x0e)[0]
    o, end = 0x14, len(b)
    while o + 4 <= end:
        v = _u32(b, o)
        if o < v < end and b[v] in (1, 2, 3):          # the first command record ends the tables
            end = v
        o += 4
    t0 = end
    while t0 + 16 <= names_at and b[t0] in (1, 2, 3):
        t0 += 16
    names = [names_at + 4 * i for i in range(n_names)]
    skip = set(range(names_at, names_at + 4 * n_names))
    ptrs = [p for p in range(0x14, end, 4)
            if t0 <= _u32(b, p) < len(b) and _u32(b, p) not in skip and (_u32(b, p) == t0 or b[_u32(b, p) - 1] == 0)]
    return end, t0, ptrs, names


def _cstr(b, o):
    return b[o:b.index(b"\0", o)]


def _chars(b):
    """a line's length in the script's position unit: a double-byte character is one, CR LF is one"""
    n, i = 0, 0
    while i < len(b):
        c = b[i]
        i += 2 if (0x81 <= c <= 0x9F or 0xE0 <= c <= 0xFC or (c == 0x0D and b[i + 1:i + 2] == b"\n")) else 1
        n += 1
    return n


def merge_msg_us(ub, full):
    lines = msg_us()[full]
    if not lines:
        return ub
    end, t0, ptrs, names = msg_layout(ub)
    out = bytearray(ub[:t0])
    at, done = {}, set()
    for i, p in enumerate(ptrs):
        old = _cstr(ub, _u32(ub, p))
        text = lines.get(str(i))
        if text is None:
            if old:
                raise SystemExit(f"{full}: line {i} ({old[:40]!r}) is not in msg_us.txt")
            new = old
        elif text == "=":
            new = old
        else:
            segs = [cnfont.enc(x.replace("/", "\r\n")) for x in text.split("|")]
            new = b"".join(segs)
            # the line's waits move to our segment ends; its end commands to our length
            ln, ncmd, _ = struct.unpack_from(">HBB", ub, p - 4)
            cmd, olen = _u32(ub, p + 4), _chars(old)
            recs = [cmd + 16 * k for k in range(ncmd) if ub[cmd + 16 * k] in (1, 2)]
            mids = sorted({struct.unpack_from(">H", ub, r + 6)[0] for r in recs} - {0, olen})
            if len(mids) != len(segs) - 1:
                raise SystemExit(f"{full}: line {i} pauses {len(mids)} times in the US, ours has {len(segs) - 1}")
            ends, n = {}, 0
            for m, sg in zip(mids, segs):
                n += _chars(sg)
                ends[m] = n
            ends[olen] = _chars(new)
            for r in recs:
                v = struct.unpack_from(">H", ub, r + 6)[0]
                if v in ends:
                    struct.pack_into(">H", out, r + 6, ends[v])
            if ln == len(old):
                struct.pack_into(">H", out, p - 4, len(new))
        done.add(str(i))
        key = (_u32(ub, p), new)                        # pointers that shared a string keep sharing it
        if key not in at:
            at[key] = len(out)
            out += new + b"\0"
        struct.pack_into(">I", out, p, at[key])
    while len(out) % 4:
        out += b"\0"
    names_at = len(out)
    struct.pack_into(">I", out, 0x10, names_at)
    out += b"\0" * (4 * len(names))
    for k, q in enumerate(names):
        old = _cstr(ub, _u32(ub, q))
        text = lines.get(f"name{k}", "=")
        new = old if text == "=" else cnfont.enc(text)
        struct.pack_into(">I", out, names_at + 4 * k, len(out))
        out += new + b"\0"
        done.add(f"name{k}")
    extra = set(lines) - done
    if extra:
        raise SystemExit(f"{full}: msg_us.txt lines the file lacks: {sorted(extra)}")
    return bytes(out)


# ---- cutscene subtitles (auth.bin) ------------------------------------------------------------------
# A cutscene's auth.bin holds nodes: a 16-byte id, u32 type, u32 size, ... The subtitle node (type 0x14):
# id[16], 0x14, size (= 0x10 + count * 0x110), 0, 0, count, 0x10, 0, 0, then `count` records of 0x110 bytes:
# u32 start frame, u32 end frame, 0, 0, text[0x100] (NUL-ended; a literal \n breaks the line). The US release
# re-timed many subtitles (and re-exported 22 cutscenes with new node ids, so the patch's Japanese-made files
# break the camera there). So the US file is kept, and each US record takes the text of the patch's record that
# overlaps it most in time (at least 30% of the US line); a US line the patch has nothing for (captions and
# shouts the US added) takes ours from translation/cn/auth_extra.txt, else stays English.
AUTH_EXTRA = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translation", "cn",
                                           "auth_extra.txt"))
_auth_extra = None


def auth_extra():
    global _auth_extra
    if _auth_extra is None:
        _auth_extra = {}
        for line in open(AUTH_EXTRA, encoding="utf-8"):
            if line.startswith("#") or not line.strip():
                continue
            name, start, text = line.rstrip("\n").split("\t")
            _auth_extra[(name, int(start))] = cnfont.enc(text)
    return _auth_extra


def load_lyrics(path):
    """Karaoke cutscene lyrics (--lyrics): a TSV kept outside git (lyrics are copyrighted; the player's own sheet,
    _scratch/karaoke/lyrics_cn.tsv): row<TAB>scene<TAB>line<TAB>start<TAB>end<TAB>time<TAB>song<TAB>same as[<TAB>English]
    <TAB>Chinese; '#' lines are comments. An empty Chinese cell takes the row named in 'same as' (#N, or #N+M for
    one subtitle holding both lines, joined by a line break); '/' in the Chinese breaks the line. Each line joins
    auth_extra.txt's (scene, start) table. Problems are listed by row number (the lyrics are not printed)."""
    rows = {}
    for line in open(path, encoding="utf-8-sig").read().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        f = line.split("\t")
        rows[f[0].strip()] = f

    def text(r, seen):
        f = rows[r]
        t = f[9].strip() if len(f) > 9 else ""
        if t:
            return t
        ref = f[7].strip().lstrip("#") if len(f) > 7 else ""
        if not ref:
            return None
        parts = [x.strip().lstrip("#") for x in ref.split("+")]
        if r in seen or any(x not in rows for x in parts):
            raise ValueError(f"--lyrics: row {r}: 'same as' {f[7].strip()} names no row (or loops)")
        got = [text(x, seen | {r}) for x in parts]
        return None if None in got else " / ".join(got)

    ex, bad = auth_extra(), []
    for r, f in rows.items():
        t = text(r, frozenset())
        if t is None:
            continue
        t = "\\n".join(x.strip() for x in t.split("/"))
        try:
            b = cnfont.enc(t)
        except Exception:
            miss = []
            for ch in t:
                try:
                    cnfont.enc(ch)
                except Exception:
                    miss.append(ch)
            bad.append(f"row {r}: not in the font: {''.join(sorted(set(miss)))}")
            continue
        if len(b) > 0xFF:
            bad.append(f"row {r}: {len(b)} bytes (255 at most)")
            continue
        unchecked = "".join(sorted({ch for ch in t if not cnfont.known(ch)}))
        if unchecked:      # the slot is only the recognizer's guess: check it with charsheet.py, then checked.tsv
            print(f"--lyrics row {r}: not yet checked by eye: {unchecked}")
        ex[(f[1].strip().lower(), int(f[3]))] = b
    if bad:
        raise SystemExit("--lyrics " + path + ":\n  " + "\n  ".join(bad))
    return len(rows)


def scene_name(where):
    """the scene a cutscene file belongs to: a010 for data/auth/a010/a010.par/a010_cmn.par/Auth.bin,
    s1015_hand_npc_01 for data/zact.par/s1015_hand_npc_01/s1015_hand_npc_01.par/s1015_hand_npc_01_cmn.par/Auth.bin"""
    p = where.replace("\\", "/").split("/")
    n = p[-2].rsplit(".", 1)[0].lower() if len(p) > 1 else ""
    return n[:-4] if n.endswith("_cmn") else n


def extra_line(name, start):
    """our line for a US subtitle (auth_extra.txt names a scene in full, or by its number: a010)"""
    ex = auth_extra()
    return ex.get((name, start), ex.get((name.split("_")[0], start)))


def wants_extra(full):
    """True when the archive entry `full` is, or holds, a scene auth_extra.txt has lines for"""
    scenes = {n for n, _ in auth_extra()}
    for comp in full.lower().replace("\\", "/").split("/"):
        stem = comp[:-4] if comp.endswith(".par") else comp
        stem = stem[:-4] if stem.endswith("_cmn") else stem
        if stem in scenes or (stem.split("_")[0] in scenes and stem[:1] in "abcde"):
            return True
    return False


def apply_extra(par, j, full, stats):
    """our lines (auth_extra.txt) into entry j of `par`, in a scene the patch left alone (the US release added
    the line: the Japanese scene has none, or another one). Returns True when the entry changed."""
    if full.lower().endswith("auth.bin"):
        b = par.plain(j)
        data = merge_auth(b, None, full, stats)
        if data == b:
            return False
        par.set_body(j, data, 0, 0)
        return True
    n = nested(par, j)
    if n is None:
        return False
    changed = False
    for path, k in n.paths().items():
        if wants_extra(f"{full}/{path}") and apply_extra(n, k, f"{full}/{path}", stats):
            changed = True
    if changed:
        par.set_body(j, n.write(), 0, 0)
    return changed


def auth_subs(b):
    """[(record offset, start, end)] lists, one per subtitle node"""
    out = []
    for o in range(0x10, len(b) - 0x20, 0x10):
        t, size = struct.unpack_from(">II", b, o)
        if t != 0x14:
            continue
        cnt, hl = struct.unpack_from(">II", b, o + 0x10)
        if hl == 0x10 and size == 0x10 + cnt * 0x110 and o + 0x20 + cnt * 0x110 <= len(b):
            out.append([(o + 0x20 + k * 0x110,) + struct.unpack_from(">II", b, o + 0x20 + k * 0x110) for k in range(cnt)])
    return out


def merge_auth(us_b, cn_b, where, stats):
    us_n = auth_subs(us_b)
    cn_n = auth_subs(cn_b) if cn_b is not None else [[] for _ in us_n]
    if len(us_n) != len(cn_n):
        print(f"  note: {where}: {len(us_n)} US and {len(cn_n)} CN subtitle nodes, kept the US file", file=sys.stderr)
        stats["cutscene kept English (no match)"] += 1
        return us_b
    name = scene_name(where)
    out = bytearray(us_b)
    for un, cn in zip(us_n, cn_n):
        for (r, s, e) in un:
            best, bo = None, 0
            for c in cn:
                ov = min(e, c[2]) - max(s, c[1])
                if ov > bo:
                    best, bo = c, ov
            if best is not None and bo >= 0.3 * max(1, e - s):
                text = cn_b[best[0] + 0x10:best[0] + 0x110].split(b"\0")[0]
                stats["subtitles from CN"] += 1
            elif extra_line(name, s) is not None:
                text = extra_line(name, s)
                stats["subtitles ours (US-only lines)"] += 1
            else:
                if us_b[r + 0x10]:
                    stats["subtitles left English"] += 1
                    print(f"  note: {where}: US line at {s} left English", file=sys.stderr)
                continue
            if len(text) > 0xFF:
                raise ValueError(f"{where}: subtitle at {s} longer than 255 bytes")
            out[r + 0x10:r + 0x110] = text + bytes(0x100 - len(text))
    return bytes(out)


# ---- STID string tables (data/stage/flag_data/street_name.dat) ------------------------------------
# Groups, one after another: u16 (little-endian) file offset of the next group, the group's name
# ("STID_ST_KAMURO") with a NUL, then entries [u8 id][u8 length][text][NUL], then ff ff. The US and the
# Japanese files have the same groups and ids (the US text differs); the patch rebuilt the Japanese one.

def take_cn(cn, jp):
    """The patch's text replaces the US's unless the patch left it as the Japanese with kana in it (names in
    kanji read the same in Chinese, so the same bytes still count as translated)."""
    if cn is None or cn == b"":
        return False
    if cn != jp:
        return True
    if all(c < 0x80 for c in cn):  # the same ASCII (numbers, Latin names): not a translation
        return False
    t = cn.decode("cp932", "replace")
    return not any("\u3041" <= ch <= "\u30fa" for ch in t)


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
            if k in cnd and take_cn(cnd[k], jpd.get(k)):
                it[1] = cnd[k]
                stats["taken from CN"] += 1
            else:
                stats["kept (US)"] += 1
    return stid_write(us)


STID_FILES = {"data/stage/flag_data/street_name.dat"}


# ---- mail table (data/scenario/mail.bin) ---------------------------------------------------------
# Big-endian: u32 offset of the records, u32 count, u32 (17); records of 9 u32: sender, subject, offset and
# count of the body's line pointers, 0, the mail's key (internal), kind, the sender as listed, 0; then the
# line-pointer arrays (0 = blank line), then the NUL-terminated strings. Mail i is the same mail in the US and
# Japanese files; the US breaks the bodies into other lines, so a body is taken whole.

MAIL_TEXT = (0, 1, 7)   # sender, subject, sender as listed (5, the key, stays the US's)


def mail_read(d):
    w = lambda o: struct.unpack_from(">I", d, o)[0]
    s = lambda o: d[o:d.index(b"\0", o)] if o else None
    base, n = w(0), w(4)
    recs = []
    for i in range(n):
        f = [w(base + 36 * i + 4 * k) for k in range(9)]
        lines = [s(w(f[2] + 4 * k)) for k in range(f[3])]
        recs.append(([s(v) if k in MAIL_TEXT + (5,) else v for k, v in enumerate(f)], lines))
    return base, recs


def mail_write(head, base, recs):
    arrays = base + 36 * len(recs)
    pool_at = arrays + 4 * sum(len(l) for _, l in recs)
    pool, where = bytearray(), {}

    def ref(t):
        if t is None:
            return 0
        if t not in where:
            where[t] = pool_at + len(pool)
            pool.extend(t + b"\0")
        return where[t]

    out = bytearray(head[:base])
    lines_out, at = bytearray(), arrays
    for f, lines in recs:
        g = list(f)
        for k in (0, 1):
            g[k] = ref(f[k])
        g[2], g[3] = at, len(lines)
        for t in lines:
            lines_out += struct.pack(">I", ref(t))
        at += 4 * len(lines)
        g[5], g[7] = ref(f[5]), ref(f[7])
        out += struct.pack(">9I", *g)
    return bytes(out + lines_out + pool)


def merge_mail(us_b, jp_b, cn_b, stats):
    base, us = mail_read(us_b)
    _, jp = mail_read(jp_b)
    _, cn = mail_read(cn_b)
    if not (len(us) == len(jp) == len(cn)):
        raise ValueError("mail.bin: the files have different mail counts")
    for (uf, ul), (jf, jl), (cf, cl) in zip(us, jp, cn):
        for k in MAIL_TEXT:
            if take_cn(cf[k], jf[k]):
                uf[k] = cf[k]
                stats["text taken from CN"] += 1
        if cl != jl or any(take_cn(t, t) for t in cl):
            ul[:] = cl
            stats["body taken from CN"] += 1
        else:
            stats["body kept (US)"] += 1
    return mail_write(us_b, base, us)


# ---- scenario script (data/scenario/scenario.bin) -------------------------------------------------
# A big-endian bytecode file; u32 at 0x1c = where its strings start. The patch changed only string pointers
# (the scene titles, appended to the end of the file). The US script is the Japanese one with insertions,
# so the two are aligned word by word (string pointers and offsets as wildcards); each pointer the patch
# changed then names the US field to point at the same Chinese string, appended to the US file.

def merge_scenario(us_b, jp_b, cn_b, stats):
    import difflib
    w = lambda d, o: struct.unpack_from(">I", d, o)[0]
    cstr = lambda d, o: d[o:d.index(b"\0", o)]
    up, jpool = w(us_b, 0x1C), w(jp_b, 0x1C)
    if w(cn_b, 0x1C) != jpool or cn_b[:jpool] == jp_b[:jpool]:
        raise ValueError("scenario.bin: unexpected patch layout")
    isp = lambda d, v, pool: pool <= v < len(d) and d[v - 1] == 0

    def toks(d, pool):
        return [("P" if isp(d, v, pool) else "N" if 0x100 <= v < 0x80000000 else v)
                for v in (w(d, o) for o in range(0, pool, 4))]

    sm = difflib.SequenceMatcher(None, toks(us_b, up), toks(jp_b, jpool), autojunk=False)
    jp2us = {}
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            jp2us[b + k] = a + k
    out = bytearray(us_b)
    added = {}
    for o in range(0, jpool, 4):
        jv, cv = w(jp_b, o), w(cn_b, o)
        if jv == cv:
            continue
        a = jp2us.get(o // 4)
        if a is None or not isp(us_b, w(us_b, 4 * a), up) or not isp(cn_b, cv, jpool):
            stats["changed pointer not placed"] += 1
            continue
        t = cstr(cn_b, cv)
        if t not in added:
            added[t] = len(out)
            out += t + b"\0"
        struct.pack_into(">I", out, 4 * a, added[t])
        stats["pointer to CN text"] += 1
    stats["CN strings"] = len(added)
    return bytes(out)


# ---- column tables (magic 20 07 03 19: minigame opponents, cabaret items ...) ------------------------
# Big-endian: magic, u32 column count, u32 row count, 0; per column 48 bytes of name ("name\0string_idx]")
# and u32 type, item count, data size, 0; then each column's data in order, padded to 4. String columns
# store rows three ways: type 0 one string per row; type 1 unique strings then one index byte per row;
# type 2 [u16 row][string] for the rows that have one. String columns are merged row by row; the rest
# (game values) stay the US's.

TBL_MAGIC = b"\x20\x07\x03\x19"


def tbl_read(d):
    n, rows = struct.unpack_from(">II", d, 4)
    cols, o = [], 0x10
    for _ in range(n):
        cols.append([d[o:o + 48]] + list(struct.unpack_from(">4I", d, o + 48)))
        o += 64
    data = []
    for c in cols:
        data.append(d[o:o + c[3]])
        o += c[3]
    if o != len(d):
        raise ValueError("column table: sizes do not add up")
    return rows, cols, data


def tbl_dec(t, n, data, rows):
    out, p = [None] * rows, 0
    def cstr():
        nonlocal p
        e = data.index(b"\0", p)
        s, p = data[p:e], e + 1
        return s
    if t == 0:
        for r in range(n):
            out[r] = cstr()
    elif t == 1:
        pool = [cstr() for _ in range(n)]
        for r in range(rows):
            out[r] = pool[data[p + r]]
    elif t == 2:
        for _ in range(n):
            r = struct.unpack_from(">H", data, p)[0]
            p += 2
            out[r] = cstr()
    else:
        raise ValueError(f"column table: string column of type {t}")
    return out


def tbl_enc(t, vals):
    if t == 1:
        pool = list(dict.fromkeys(vals))
        if len(pool) > 255 or None in pool:
            return tbl_enc(0, vals)
        b, n = b"".join(s + b"\0" for s in pool) + bytes(pool.index(s) for s in vals), len(pool)
    elif t == 2:
        ent = [(r, s) for r, s in enumerate(vals) if s is not None]
        b, n = b"".join(struct.pack(">H", r) + s + b"\0" for r, s in ent), len(ent)
    else:
        t, b, n = 0, b"".join((s or b"") + b"\0" for s in vals), len(vals)
    return t, n, b + bytes(-len(b) % 4)


def tbl_sigs(rows, cols, data):
    """Each row's game values (the non-string columns), to pair the rows of two versions of a table."""
    sig = [[] for _ in range(rows)]
    for c, d in zip(cols, data):
        if b"\0string" in c[0] or not rows:
            continue
        w = len(d) // rows
        if w == 0 or len(d) - w * rows >= 4:
            continue
        for r in range(rows):
            sig[r].append(d[r * w:(r + 1) * w])
    return [tuple(x) for x in sig]


TABLE_ROWS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translation", "cn", "table_rows.tsv")
TABLE_TEXT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translation", "cn", "table_text.tsv")


def tsv(path):
    if not os.path.exists(path):
        return []
    return [l.rstrip("\n").split("\t") for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")]


LAYOUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translation", "cn", "layout.tsv")


def layout_rows(full):
    """translation/cn/layout.tsv rows for one archive entry: (offset, US value, new value), floats."""
    return [(int(o, 16), float(a), float(b)) for w, o, a, b, *_ in tsv(LAYOUT) if w.lower() == full.lower()]


def apply_layout(data, full):
    """The US layout file with our values at the listed offsets (big-endian floats); each US value is checked."""
    b = bytearray(data)
    for off, was, now in layout_rows(full):
        have = struct.unpack_from(">f", b, off)[0]
        if have != was:
            raise ValueError(f"layout.tsv: {full} {off:#x} holds {have}, not the US {was}")
        struct.pack_into(">f", b, off, now)
    return bytes(b)


# columns whose ASCII text the patch kept from the Japanese on purpose: the objective titles read "Chapter1-2" in
# 美希命's edition, where the US says "Part I Chapter 2: Cut Off"
TBL_TAKE_ASCII = {("data/bootpar/boot.par/explanation.bin", 0)}


def tbl_hand_pairs(where):
    """translation/cn/table_rows.tsv: {US row: JP row} for a table with no game values to pair by, or None."""
    pairs = {}
    for w, ur, jr in tsv(TABLE_ROWS):
        if w.lower() == where.lower():
            (u0, u1), (j0, j1) = (map(int, x.split("-")) for x in (ur, jr))
            if u1 - u0 != j1 - j0:
                raise ValueError(f"table_rows.tsv: {where} {ur} and {jr} differ in length")
            pairs.update(zip(range(u0, u1 + 1), range(j0, j1 + 1)))
    return pairs or None


def tbl_pairs(us, jp):
    """{US row: JP row}: all rows when the tables have the same rows, else the rows whose game values match in
    order (the US added or dropped rows: explanation.bin, substory_result.bin, complete_minigame.bin)."""
    if len(us) == len(jp):
        return dict(enumerate(range(len(jp))))
    pairs = {}
    for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, jp, us, autojunk=False).get_opcodes():
        if tag == "equal" or tag == "replace" and a1 - a0 == b1 - b0:
            pairs.update(zip(range(b0, b1), range(a0, a1)))
    return pairs


TABLE_KEYS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translation", "cn", "table_keys.tsv")
KEYS = None   # {(table, column): {English key: the bytes our text patch gives that program string}}, from --eboot


# ---- the street objects' names (data/reactive_obj/robj_parameter.rop, "armp") ------------------------------
# Fixed-size records, the same layout in all three versions; each object's display name (the HUD shows it when
# the player picks the object up: Garbage Pail, Red Bicycle) follows a run of ff bytes (eight, seven where the
# eighth is a value, two before the blasts' names), zero padded. The US release changed only those names; the
# patch translated them (and the developers' names, which the US left Japanese and which stay so here). Each name
# the patch translated goes into the US file at the same place; only bytes the US or the patch changed change.

ROP_FILES = {"data/reactive_obj/robj_parameter.rop"}


def merge_rop(us_b, jp_b, cn_b, stats):
    if not (len(us_b) == len(jp_b) == len(cn_b)) or us_b[:4] != b"armp":
        raise ValueError("robj_parameter.rop: not the layout this merge knows")
    out = bytearray(us_b)
    s = 8
    while True:
        s = jp_b.find(b"\xff" * 2, s)
        if s < 0:
            break
        s += 2
        while s < len(jp_b) and jp_b[s] == 0xFF:
            s += 1
        if s >= len(jp_b) or not all(x[s - 2:s] == b"\xff" * 2 for x in (us_b, cn_b)) or jp_b[s] == 0:
            continue
        ends = [x.index(b"\0", s) for x in (jp_b, us_b, cn_b)]
        e = max(ends)
        if any(any(x[n:e]) for x, n in zip((jp_b, us_b, cn_b), ends)):
            continue                      # not a zero-padded name: leave it
        j, u, c = (x[s:n] for x, n in zip((jp_b, us_b, cn_b), ends))
        if take_cn(c, j) and c != u:
            out[s:e] = c + bytes(e - s - len(c))
            stats["names taken from CN"] += 1
        elif u:
            stats["names kept (US)"] += 1
        s = e
    return bytes(out)


def load_keys(eboot):
    """translation/cn/table_keys.tsv against the US EBOOT and our menu tables (make_patch.py)"""
    global KEYS
    import make_patch
    lines, bad, _, _ = make_patch.build(eboot)
    if bad:
        raise SystemExit(f"the menu tables have {bad} problems (make_patch.py)")
    elf = make_patch.Elf(eboot)
    KEYS = {}
    for w, col, addrs in tsv(TABLE_KEYS):
        m = KEYS.setdefault((w.lower(), int(col)), {})
        for a in addrs.split(","):
            va = int(a, 16)
            o = elf.off(va)
            en = elf.b[o:elf.b.index(b"\0", o)]
            m[en] = lines[va][1].split(b"\0")[0] if va in lines else en


def merge_tbl(us_b, jp_b, cn_b, stats, where=""):
    rows, uc, ud = tbl_read(us_b)
    jrows, jc, jd = tbl_read(jp_b)
    crows, cc, cd = tbl_read(cn_b)
    if not (jrows == crows and [c[0] for c in uc] == [c[0] for c in jc] == [c[0] for c in cc]):
        raise ValueError("column table: the files have different columns")
    pairs = tbl_hand_pairs(where) or tbl_pairs(tbl_sigs(rows, uc, ud), tbl_sigs(jrows, jc, jd))
    if rows != jrows and not any(b"\0string" not in c[0] and len(set(tbl_sigs(rows, [c], [d]))) > 1
                                  for c, d in zip(uc, ud)) and not tbl_hand_pairs(where):
        raise ValueError(f"column table {where}: the US added or dropped rows and nothing pairs them "
                         "(translation/cn/table_rows.tsv)")
    ours = {(int(r), int(k)): cnfont.enc(t.replace("\\n", "\n"))
            for w, r, k, t in tsv(TABLE_TEXT) if w.lower() == where.lower()}
    if rows != jrows:
        stats["rows the US added or changed (kept)"] += rows - len(pairs)
    for k, c in enumerate(uc):
        if b"\0string" not in c[0]:
            continue
        u = tbl_dec(c[1], c[2], ud[k], rows)
        j = tbl_dec(jc[k][1], jc[k][2], jd[k], jrows)
        n = tbl_dec(cc[k][1], cc[k][2], cd[k], jrows)
        keyed = any(w.lower() == where.lower() and int(col) == k for w, col, _ in tsv(TABLE_KEYS))
        if keyed and KEYS is None:
            raise SystemExit(f"{where}: column {k} holds keys of the program (table_keys.tsv): give --eboot")
        km = KEYS.get((where.lower(), k)) if keyed else None
        for r in range(rows):
            if km is not None:      # a key: the program's own string, as our text patch leaves it
                if u[r] and km.get(u[r], u[r]) != u[r]:
                    u[r] = km[u[r]]
                    stats["keys: the program's text"] += 1
                elif u[r]:
                    stats["keys kept (US)"] += 1
                continue
            if (r, k) in ours:
                u[r] = ours[(r, k)]
                stats["text ours (US-only rows)"] += 1
            elif r in pairs and u[r] is not None and (take_cn(n[pairs[r]], j[pairs[r]]) or n[pairs[r]] and (
                    where.lower(), k) in TBL_TAKE_ASCII):
                u[r] = n[pairs[r]]
                stats["text taken from CN"] += 1
            elif u[r]:
                stats["text kept (US)"] += 1
        c[1], c[2], ud[k] = tbl_enc(c[1], u)
        c[3] = len(ud[k])
    out = bytearray(us_b[:0x10])
    for c in uc:
        out += c[0] + struct.pack(">4I", *c[1:5])
    for d in ud:
        out += d
    return bytes(out)


# ---- indexed string lists (dispose_string.bin: enemy and boss names among the model and behaviour names) ----
# Big-endian: u16 count, u16 0, u32 offset of the offset table (8), the offsets, then the strings. The game
# reads them by index, and the US release dropped a name (JP 1310, 実験体アラハバキＡ): every string after it
# sits one place earlier, so the patch's Japanese-layout file would hand the US data wrong model names. The US
# list stays; each US string whose Japanese counterpart the patch translated takes the patch's text. Strings
# pair where the identifiers match; a block of names of another length needs translation/cn/table_rows.tsv.

def strlist_read(d):
    n, off = struct.unpack_from(">H", d, 0)[0], struct.unpack_from(">I", d, 4)[0]
    if off != 8:
        raise ValueError("string list: table not at 8")
    return [d[o:d.index(b"\0", o)] for o in struct.unpack_from(f">{n}I", d, 8)]


def strlist_write(head, strs):
    out, body = bytearray(head[:8]), bytearray()
    struct.pack_into(">H", out, 0, len(strs))
    base = 8 + 4 * len(strs)
    for t in strs:
        out += struct.pack(">I", base + len(body))
        body += t + b"\0"
    return bytes(out + body)


def merge_strlist(us_b, jp_b, cn_b, stats, where):
    u, j, c = strlist_read(us_b), strlist_read(jp_b), strlist_read(cn_b)
    if len(c) != len(j):
        raise ValueError(f"{where}: the patch's list has another length than the Japanese")
    hand = tbl_hand_pairs(where) or {}
    pairs = {}
    for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, j, u, autojunk=False).get_opcodes():
        if tag == "equal" or tag == "replace" and a1 - a0 == b1 - b0:
            pairs.update(zip(range(b0, b1), range(a0, a1)))
        elif any(r in hand for r in range(b0, b1)):
            pairs.update({r: hand[r] for r in range(b0, b1) if r in hand})
        else:
            stats["strings the US changed (kept)"] += b1 - b0
            print(f"  note: {where}: US strings {b0}-{b1 - 1} pair with nothing, kept", file=sys.stderr)
    for r, q in pairs.items():
        if c[q] != j[q] and take_cn(c[q], j[q]):
            u[r] = c[q]
            stats["text taken from CN"] += 1
    return strlist_write(us_b, u)


# ---- tutorial goals (data/scenario/tutorial.bin) -------------------------------------------------
# Big-endian: 0, u32 offset of the records (0x10), u32 count; records of 0x50 bytes; then the strings.
# The three files have the same records word for word but the string pointers, so each US pointer whose
# Chinese text replaces the US's points at it, appended to the US file.

def merge_tutorial(us_b, jp_b, cn_b, stats):
    w = lambda d, o: struct.unpack_from(">I", d, o)[0]
    cstr = lambda d, o: d[o:d.index(b"\0", o)]
    end = w(us_b, 4) + 0x50 * w(us_b, 8)
    if us_b[:12] != jp_b[:12] or cn_b[:12] != jp_b[:12]:
        raise ValueError("tutorial.bin: different record tables")
    isp = lambda d, v: end <= v < len(d) and d[v - 1] == 0
    out, added = bytearray(us_b), {}
    for o in range(0, end, 4):
        u, j, c = w(us_b, o), w(jp_b, o), w(cn_b, o)
        if not (isp(us_b, u) and isp(jp_b, j) and isp(cn_b, c)):
            if len({u, j, c}) > 1:
                raise ValueError(f"tutorial.bin: records differ at {o:#x}")
            continue
        t = cstr(cn_b, c)
        if not take_cn(t, cstr(jp_b, j)):
            stats["kept (US)"] += 1
            continue
        if t not in added:
            added[t] = len(out)
            out += t + b"\0"
        struct.pack_into(">I", out, o, added[t])
        stats["taken from CN"] += 1
    return bytes(out)


# ---- string lists without offsets (data/minigame/cabaret/common_param.bin) -------------------------
# Strings one after another with small binary fields between them and nothing that points into the file
# (the patch's file is another size and works). When the three files have the same binary pieces between
# their strings, the strings are swapped one for one.

SKEL_STR = __import__("re").compile(rb"(?:[\x20-\x7e\x0a\xa0-\xdf]|[\x81-\x9f\xe0-\xfc][\x40-\xfc])+(?=\x00)")
SKEL_FILES = {"data/minigame/cabaret/common_param.bin"}


def skel_split(d):
    segs, p = [], 0
    for m in SKEL_STR.finditer(d):
        if m.end() - m.start() < 2:
            continue
        segs += [d[p:m.start()], m.group()]
        p = m.end()
    return segs + [d[p:]]


def merge_skel(us_b, jp_b, cn_b, stats):
    u, j, c = skel_split(us_b), skel_split(jp_b), skel_split(cn_b)
    if not (len(u) == len(j) == len(c) and u[0::2] == j[0::2] == c[0::2]):
        raise ValueError("string list: the files differ between their strings")
    for k in range(1, len(u), 2):
        if take_cn(c[k], j[k]):
            u[k] = c[k]
            stats["taken from CN"] += 1
        else:
            stats["kept (US)"] += 1
    return b"".join(u)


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


def art_loader(us_root, cn_root):
    """load(kind, path) for cn_art.build's `from` lines: a file of the US game ("us") or of the patch ("cn"),
    the path going into archives (data/2d/cse.par/pjz_title.par/x.dds)"""
    def load(kind, path):
        root = {"us": us_root, "cn": cn_root}[kind]
        parts = path.split("/")
        for k in range(1, len(parts) + 1):
            p = find_ci(root, "/".join(parts[:k]))
            if p:
                break
        else:
            raise ValueError(f"{kind}: no {path}")
        b, rest = open(p, "rb").read(), parts[k:]
        while rest:
            par = Par(b)
            pp, n = par.paths(), 1
            while "/".join(rest[:n]) not in pp:
                n += 1
                if n > len(rest):
                    raise ValueError(f"{kind}: no {path}")
            b, rest = par.plain(pp["/".join(rest[:n])]), rest[n:]
        return b
    return load


def art_only(us_root, cn_root, done):
    """the US files the art table names with no counterpart in the patch (the loading pictures with the US
    logo): (rel, data) drawn from the US file and other textures (`from` lines)"""
    load = art_loader(us_root, cn_root)
    for pat, _ in ART:
        if any(ch in pat for ch in "*?[") or ".par/" in pat.lower() or pat.lower() in done:
            continue
        us_p = find_ci(us_root, pat)
        if us_p:
            yield pat, cn_art.build(pat, open(us_p, "rb").read(), None, ART, load)


def extra_only(us_root, written, stats):
    """the US cutscene files the patch did not change (or does not have) that hold scenes auth_extra.txt has
    lines for: (rel, data)"""
    for d in ("data/auth", "data/zact"):
        base = os.path.join(us_root, *d.split("/"))
        if not os.path.isdir(base):
            continue
        for r, _, fs in os.walk(base):
            for f in fs:
                rel = os.path.relpath(os.path.join(r, f), us_root).replace("\\", "/")
                if rel.lower() in written or not f.lower().endswith(".par") or not wants_extra(rel):
                    continue
                b = open(os.path.join(r, f), "rb").read()
                if b[:4] != b"PARC":
                    continue
                par, changed = Par(b), False
                for path, j in par.paths().items():
                    if wants_extra(f"{rel}/{path}") and apply_extra(par, j, f"{rel}/{path}", stats):
                        changed = True
                if changed:
                    yield rel, par.write()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--us", required=True)
    ap.add_argument("--jp", required=True, action="append")
    ap.add_argument("--cn", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--take-us-changed", action="append", default=[])
    ap.add_argument("--eboot", help="the US EBOOT.elf: table cells the program matches (table_keys.tsv) take the "
                    "text our menu patch gives its strings")
    ap.add_argument("--lyrics", help="karaoke cutscene lyrics sheet (load_lyrics; kept outside git)")
    ap.add_argument("--karaoke", help="folder of the karaoke minigame's Chinese lyric pictures (cn_art.add_karaoke; "
                    "kept outside git)")
    a = ap.parse_args()
    if a.karaoke:
        print(f"karaoke: {cn_art.add_karaoke(ART, a.karaoke)} lyric pictures from {a.karaoke}")
    if a.lyrics:
        print(f"lyrics: {load_lyrics(a.lyrics)} rows from {a.lyrics}")
    if a.eboot:
        load_keys(a.eboot)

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
        elif us_b[:4] == TBL_MAGIC and jp_b and jp_b != us_b and jp_b[:4] == TBL_MAGIC and cn_b[:4] == TBL_MAGIC:
            s = Counter()
            data = merge_tbl(us_b, jp_b, cn_b, s, rel)
            how = "merged column table: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        elif rel.lower() in ROP_FILES and jp_b and jp_b != us_b:
            s = Counter()
            data = merge_rop(us_b, jp_b, cn_b, s)
            how = "merged object names: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        elif rel.lower() in SKEL_FILES and jp_b and jp_b != us_b:
            s = Counter()
            data = merge_skel(us_b, jp_b, cn_b, s)
            how = "merged string list: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        elif rel.lower() == "data/scenario/tutorial.bin" and jp_b and jp_b != us_b:
            s = Counter()
            data = merge_tutorial(us_b, jp_b, cn_b, s)
            how = "merged tutorial goals: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        elif rel.lower() == "data/scenario/scenario.bin" and jp_b and jp_b != us_b:
            s = Counter()
            data = merge_scenario(us_b, jp_b, cn_b, s)
            how = "merged script strings: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
        elif rel.lower() == "data/scenario/mail.bin" and jp_b and jp_b != us_b:
            s = Counter()
            data = merge_mail(us_b, jp_b, cn_b, s)
            how = "merged mail table: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items()))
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
    done = {x.lower() for x in files}
    written = {l.split(":")[0][9:].lower() for l in lines if l.startswith("write    ")}
    s = Counter()
    for rel, data in extra_only(a.us, written, s):
        dst = os.path.join(a.out, "USRDIR", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst + ".tmp", "wb") as f:
            f.write(data)
        os.replace(dst + ".tmp", dst)
        lines.append(f"write    {rel}: the US scene with our subtitles (auth_extra.txt; the patch left it alone)")
    stats.update(s)
    for rel, data in art_only(a.us, a.cn, done):
        dst = os.path.join(a.out, "USRDIR", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst + ".tmp", "wb") as f:
            f.write(data)
        os.replace(dst + ".tmp", dst)
        lines.append(f"write    {rel}: the US file with our art (translation/cn/art/pieces.txt; no CN counterpart)")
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
