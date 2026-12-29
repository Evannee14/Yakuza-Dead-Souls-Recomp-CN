"""Build the Chinese menus' text patch (PS3_TEXT_PATCH, engine runtime/prx/text_patch.h) from our translation tables
and the player's EBOOT.

    python -I make_patch.py --eboot <EBOOT.elf or EBOOT_60.elf> --out <patch> [table ...]

Tables (default: every translation/cn/menus/*.txt): lines `addr<TAB>Chinese`, addr = the guest address of an English
string in the US EBOOT (BLUS30826 v1.00; EBOOT.elf and EBOOT_60.elf share their read-only data), `\\n` for a line
break, tags such as <Sign:D> or %d kept as they are, {xxxx} a raw font code. # starts a comment line. Tables are
read in name order; a later table's line replaces an earlier one's for the same address. A table whose first line
is `# encoding: utf-8` is written as UTF-8 instead: the system dialogs' text, which the engine's overlay draws with
a PC font, not the game's.

Each Chinese string is encoded for the CN font (cnfont.py) and must fit in the English string's bytes plus the zero
padding before the next string (one NUL kept). The patch carries the English bytes, so the engine writes an entry
only over the text it was made for: it is game text and stays out of git (build it at install time).
"""
import argparse
import re
import glob
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cnfont  # noqa: E402

MENUS = os.path.normpath(os.path.join(HERE, "..", "..", "translation", "cn", "menus"))


class Elf:
    def __init__(self, path):
        self.b = open(path, "rb").read()
        b = self.b
        ph = struct.unpack_from(">Q", b, 0x20)[0]
        n = struct.unpack_from(">H", b, 0x38)[0]
        self.segs = [struct.unpack_from(">IIQQQQQQ", b, ph + i * 56) for i in range(n)]

    def off(self, va):
        for t, _, o, v, _, fs, _, _ in self.segs:
            if t == 1 and v <= va < v + fs:
                return o + va - v
        raise ValueError(f"{va:#x} is not in the EBOOT's loaded data")


def text_byte(c):
    return 0x20 <= c < 0x7F or c in (9, 10) or c >= 0x80


def is_string_start(b, o):
    """a string begins at file offset o: printable (or a line break, or a font code such as \x81~ = the cross
    button), after a NUL or on a 4-byte boundary, NUL-terminated"""
    if not (0x20 <= b[o] < 0x7F or b[o] == 0x0A or 0x81 <= b[o] <= 0x9F):
        return False
    j = o
    while text_byte(b[j]):
        j += 1
    return b[j] == 0 and j - o >= 2


def string_room(b, o):
    """bytes a replacement may take at file offset o: the string's own bytes plus the zero padding before the next
    string, one NUL kept"""
    j = o
    while b[j]:
        j += 1
    room = j - o
    z = room + 1
    while b[o + z] == 0:
        z += 1
    if is_string_start(b, o + z):   # zero padding before the next string
        room = z - 1
    return room


def build(eboot, tables=None):
    """-> ({guest address: (English bytes, Chinese bytes padded to the same length)}, problems, characters used,
    lines a later table replaced)"""
    tables = tables or sorted(glob.glob(os.path.join(MENUS, "*.txt")))
    elf = Elf(eboot)
    b = elf.b
    lines, bad, used, over = {}, 0, set(), 0
    for t in tables:
        utf8 = open(t, encoding="utf-8").readline().strip() == "# encoding: utf-8"
        for n, line in enumerate(open(t, encoding="utf-8"), 1):
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            where = f"{os.path.basename(t)}:{n}"
            addr, zh = line.split("\t", 1)
            va = int(addr, 16)
            o = elf.off(va)
            # (a string of one US-font symbol: 0xBE = the result screen's percent sign, drawn as ｾ by the CN font)
            symbol = va % 4 == 0 and b[o] in (0xBC, 0xBD, 0xBE) and b[o + 1] == 0
            if not ((b[o - 1] == 0 or va % 4 == 0) and (is_string_start(b, o) or symbol
                                                         or utf8 and 0xE0 <= b[o] <= 0xEF)):
                print(f"{where}: no English string at {addr}")
                bad += 1
                continue
            room = string_room(b, o)
            try:
                zb = zh.replace("\\n", "\n").encode("utf-8") if utf8 else cnfont.enc(zh.replace("\\n", "\n"))
            except KeyError as e:
                print(f"{where}: {e.args[0]}")
                bad += 1
                continue
            fmt = re.compile(rb"%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z%]")
            if fmt.findall(b[o:o + room].split(b"\0")[0]) != fmt.findall(zb):
                print(f"{where}: {addr} printf arguments differ from the English string's: {zh}")
                bad += 1
                continue
            if len(zb) > room:
                print(f"{where}: {addr} too long, {len(zb)} bytes for {room}: {zh}")
                bad += 1
                continue
            if not utf8:
                used.update(c for c in zh if not c.isascii())
            orig = b[o:o + room + 1]
            over += va in lines     # a later table replaces an earlier one's line
            lines[va] = (orig, zb + bytes(room + 1 - len(zb)))
    bad += keywords(elf, lines)
    bad += splits(elf, lines)
    bad += words(elf, lines)
    return lines, bad, used, over


KEYWORDS = os.path.join(MENUS, "keywords.tsv")


def keywords(elf, lines):
    """menus/keywords.tsv: strings the code also compares stay English; their Chinese moves into spare room after
    another of our strings, and the UI pointers listed are pointed at it. Returns the problems."""
    if not os.path.exists(KEYWORDS):
        return 0
    bad = 0
    b = elf.b
    pointers = set()
    # every aligned word of the program that could be a pointer: a host whose middle something points at (a
    # suffix the linker merged into it) is not used
    words = set(struct.unpack_from(">%dI" % (len(b) // 4), b))
    for n, line in enumerate(open(KEYWORDS, encoding="utf-8"), 1):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        addr, refs = line.split("\t")[:2]
        va = int(addr, 16)
        if va not in lines:
            continue
        orig, new = lines.pop(va)
        zh = new.split(b"\0")[0] + b"\0"
        refs = [int(r, 16) for r in refs.split(",") if r.strip()]
        if not refs:
            continue
        target = spare(lines, pointers, words, zh)
        if target is None:
            print(f"keywords.tsv:{n}: no spare room for {addr}")
            bad += 1
            continue
        bad += point(elf, lines, pointers, refs, va, target, f"keywords.tsv:{n}")
    return bad


def spare(lines, pointers, words, zh):
    """put zh (NUL-terminated) into spare room, the tail after the Chinese of another entry, lowest address first
    (no pointer moves there; a host whose middle something points at is not used) -> its address, or None"""
    for hv in sorted(lines):
        if hv in pointers:
            continue
        ho, hn = lines[hv]
        if any(x in words for x in range(hv + 1, hv + len(hn))):
            continue
        used = len(hn.rstrip(b"\0")) + 1      # after our Chinese (and any alias already put there)
        if len(hn) - used >= len(zh):
            lines[hv] = (ho, hn[:used] + zh + hn[used + len(zh):])
            return hv + used
    return None


def point(elf, lines, pointers, refs, va, target, where):
    """aim the pointers refs (each must point at va) at target -> problems"""
    bad = 0
    for r in refs:
        ro = elf.off(r)
        if struct.unpack_from(">I", elf.b, ro)[0] != va:
            print(f"{where}: {r:08x} does not point at {va:08x}")
            bad += 1
            continue
        lines[r] = (elf.b[ro:ro + 4], struct.pack(">I", target))
        pointers.add(r)
    return bad


SPLITS = os.path.join(MENUS, "splits.tsv")


def splits(elf, lines):
    """menus/splits.tsv: one English string shown in two places that want different Chinese ("Normal": the
    camera's 正 and the difficulty 普通). The string keeps its translation from the tables; the line's Chinese
    goes into spare room and only the listed pointers are aimed at it. Returns the problems."""
    if not os.path.exists(SPLITS):
        return 0
    bad = 0
    pointers = {r for r, (o, nb) in lines.items() if len(o) == 4 and len(nb) == 4}
    words = set(struct.unpack_from(">%dI" % (len(elf.b) // 4), elf.b))
    for n, line in enumerate(open(SPLITS, encoding="utf-8"), 1):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        addr, refs, zh = line.split("\t")[:3]
        va = int(addr, 16)
        try:
            zb = cnfont.enc(zh) + b"\0"
        except KeyError as e:
            print(f"splits.tsv:{n}: {e.args[0]}")
            bad += 1
            continue
        target = spare(lines, pointers, words, zb)
        if target is None:
            print(f"splits.tsv:{n}: no spare room for {addr}")
            bad += 1
            continue
        bad += point(elf, lines, pointers, [int(r, 16) for r in refs.split(",") if r.strip()], va, target,
                     f"splits.tsv:{n}")
    return bad


WORDS = os.path.join(MENUS, "words.tsv")


def words(elf, lines):
    """menus/words.tsv: single data words the Chinese edition changes (not text): address, the US word, the new
    word. The game's code is recompiled, so only data can change (a class table's entry, ...). Returns the
    problems."""
    if not os.path.exists(WORDS):
        return 0
    bad = 0
    for n, line in enumerate(open(WORDS, encoding="utf-8"), 1):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        addr, old, new = line.split("\t")[:3]
        va, o = int(addr, 16), elf.off(int(addr, 16))
        if elf.b[o:o + 4] != bytes.fromhex(old) or va in lines:
            print(f"words.tsv:{n}: {addr} is not {old} in this program (or another table changes it)")
            bad += 1
            continue
        lines[va] = (bytes.fromhex(old), bytes.fromhex(new))
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--eboot", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("tables", nargs="*")
    a = ap.parse_args()
    lines, bad, used, over = build(a.eboot, a.tables)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("kenzan-text-patch 1\n")
        f.write("# Yakuza: Dead Souls (BLUS30826) Chinese menus; font and terms: the Chinese patch by 美希命\n")
        f.write("[EBOOT]\n" + "\n".join(f"{va:08x} {lines[va][0].hex()} {lines[va][1].hex()}" for va in sorted(lines))
                + "\n")
    print(f"{a.out}: {len(lines)} entries ({over} replaced by a later table), {bad} problems, "
          f"{len(used)} distinct characters")
    unchecked = "".join(sorted(c for c in used if not cnfont.known(c)))
    if unchecked:
        print(f"{len(unchecked)} characters not yet checked by eye (charsheet.py, then checked.tsv): {unchecked}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
