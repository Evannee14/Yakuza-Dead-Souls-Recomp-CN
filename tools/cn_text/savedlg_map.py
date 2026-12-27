"""The save list's character map (2026-12-26).

The game writes a save's SUB_TITLE and DETAIL (PARAM.SFO) by reading our CN-font Shift-JIS bytes as plain
Shift-JIS, so a Chinese character drawn in a borrowed cell comes out as that cell's Japanese character
("游戏时间" -> "游窒寧杪"). The engine's save list (vk_overlay_saves.cpp, PS3_SAVEDLG_CHARMAP) turns them back
with this table: one line per borrowed cell, "<character Shift-JIS gives><TAB><character the CN font draws>".
The launcher carries the table (launcher/src/chinese.rs). Files on disk are left as the game wrote them.

    python -I tools/cn_text/savedlg_map.py            (writes translation/cn/font/savedlg_map.tsv)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cnfont  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "translation", "cn", "font", "savedlg_map.tsv")


def build():
    m = {}
    checked = {bytes.fromhex(r[0]) for name in ("checked.tsv", "fixes.tsv") for r in cnfont._rows(name)}
    for code, ch in sorted(cnfont._code.items()):
        if not ch or (code in cnfont.KEPT and code not in checked):
            continue            # the cell still draws its own Shift-JIS character
        try:
            shown = code.decode("cp932")
        except UnicodeDecodeError:
            continue            # a cell Shift-JIS leaves unassigned: what the game writes for it is unknown
        if shown != ch and len(shown) == 1:
            if m.get(shown, ch) != ch:
                raise SystemExit(f"two cells read as {shown!r}")
            m[shown] = ch
    return m


def main():
    m = build()
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        for k in sorted(m):
            f.write(f"{k}\t{m[k]}\n")
    print(f"{len(m)} characters -> {os.path.normpath(OUT)}")


if __name__ == "__main__":
    main()
