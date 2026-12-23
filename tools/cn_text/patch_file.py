"""Rebuild a game data file with Chinese text in place of English, for the translation layer (PS3_TRANSLATION_DIR).

    python -I patch_file.py --in <US data file> --out <file in the translation dir> <table>
    python -I patch_file.py --usrdir <US USRDIR> --out-usrdir <translation dir's USRDIR>   (every data table)

Table: a `# file: <path under USRDIR>` line naming its file, then `offset<TAB>Chinese` lines (offset = file offset of an English string, hex), as in make_patch.py: `\\n` a line
break, {xxxx} a raw font code, # a comment. Each string is encoded for the CN font and must fit in the English
string's bytes plus the zero padding after it (one NUL kept), with the same printf arguments. Only the table goes in
git; the output carries the rest of the game's file, so it is built at install time from the player's copy.

The first table: translation/cn/data/caption.txt for data/scenario/caption.bin (the objective and boss captions the US
build draws under the brush titles, which 美希命's patch has in Chinese).
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cnfont                                        # noqa: E402
from make_patch import is_string_start, string_room  # noqa: E402

FMT = re.compile(rb"%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z%]")


DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "translation", "cn", "data")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--in", dest="src")
    ap.add_argument("--out")
    ap.add_argument("--usrdir")
    ap.add_argument("--out-usrdir")
    ap.add_argument("table", nargs="?")
    a = ap.parse_args()
    if a.usrdir:
        rc = 0
        for t in sorted(os.listdir(DATA)):
            if not t.endswith(".txt"):
                continue
            t = os.path.join(DATA, t)
            first = open(t, encoding="utf-8").readline()
            if not first.startswith("# file: "):
                print(f"{t}: no `# file:` line")
                rc = 1
                continue
            rel = first[8:].strip()
            rc |= patch(os.path.join(a.usrdir, rel), os.path.join(a.out_usrdir, rel), t)
        return rc
    return patch(a.src, a.out, a.table)


def patch(src, out, table):
    a = argparse.Namespace(src=src, out=out, table=table)
    b = bytearray(open(a.src, "rb").read())
    done, bad = 0, 0
    for n, line in enumerate(open(a.table, encoding="utf-8"), 1):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        where = f"{os.path.basename(a.table)}:{n}"
        off, zh = line.split("\t", 1)
        o = int(off, 16)
        if not (0 < o < len(b) and b[o - 1] == 0 and is_string_start(b, o)):
            print(f"{where}: no English string at {off}")
            bad += 1
            continue
        room = string_room(b, o)
        try:
            zb = cnfont.enc(zh.replace("\\n", "\n"))
        except KeyError as e:
            print(f"{where}: {e.args[0]}")
            bad += 1
            continue
        if FMT.findall(bytes(b[o:o + room]).split(b"\0")[0]) != FMT.findall(zb):
            print(f"{where}: {off} printf arguments differ from the English string's: {zh}")
            bad += 1
            continue
        if len(zb) > room:
            print(f"{where}: {off} too long, {len(zb)} bytes for {room}: {zh}")
            bad += 1
            continue
        b[o:o + room + 1] = zb + bytes(room + 1 - len(zb))
        done += 1
    if bad:
        print(f"{bad} problems: {a.out} not written")
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out + ".new", "wb") as f:
        f.write(b)
    os.replace(a.out + ".new", a.out)
    print(f"{a.out}: {done} strings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
