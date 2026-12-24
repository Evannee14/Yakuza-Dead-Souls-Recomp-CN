# Chinese edition: menu translation

The story text, subtitles and textures come from the Chinese patch by **[乖僻老登美希命初见中](https://space.bilibili.com/1863789519)**
([patch page](https://www.bilibili.com/video/BV1Nu4T6eEWs/); built on the Japanese release),
merged into the US game's archives by `tools/cn_merge.py` and served by the translation layer. The menus are
English strings inside the US executable, which the Chinese patch never had: they are translated here and written
over the English at load time (`PS3_TEXT_PATCH`, `engine/runtime/prx/text_patch.h`), drawn with the Chinese
patch's font. The font table and the terms come from 美希命's work, used with their permission.

## Files

| Path | What |
|---|---|
| `menus/01_*.txt`, `02_*.txt` | Our translation: `addr<TAB>Chinese`, addr = an English string's address in the US EBOOT (BLUS30826 v1.00); `\n` = line break; tags (`<Sign:D>`, `<Color:...>`, `%d`, `%s`) kept; `{xxxx}` = a raw font code |
| `menus/03_short.txt` | Our shortened versions of 美希命's lines that do not fit the English string's room |
| `pairs_hand.tsv` | `jp_addr<TAB>us_addr` pairs made by reading (and the mahjong lines, by table structure), fed to `pair_strings.py --hand`; `-` = no US string |
| `menus/50_cnpatch.txt` | 美希命's own EBOOT text (the CN patch translated the JP EBOOT's strings), moved to the US addresses by `tools/cn_text/pair_strings.py`. Read last: for the same address it replaces our line |
| `font/cnfont.tsv` | Which character each cell of the Chinese font draws, as recognized by `tools/cn_text/fontmap.py` (a guess per cell) |
| `font/checked.tsv` | Encodings checked by eye: every redrawn character the tables use (kept JIS glyphs need no check) |
| `font/fixes.tsv` | Corrections where the recognition was wrong |
| `data/*.txt` | Strings in game data files (`# file:` line, then `offset<TAB>Chinese`), written in place by `tools/cn_text/patch_file.py` |
| `art/pieces.txt` | Rectangles only: where `tools/cn_art.py` puts 美希命's Chinese art pieces (and our labels) into the US textures, at install |
| `art/labels.txt`, `art/labels/*.png` | Our own Chinese art labels for English words the patch left in Japanese (Reloading → 装填中, GOT ITEM → 获得道具, …), drawn by `tools/cn_text/draw_labels.py` (Pillow) with Noto Serif SC (SIL OFL) or Microsoft YaHei Bold (images made with Windows fonts may be distributed). Redraw after changing labels.txt |

## Build the patch

```
python -I tools/cn_text/make_patch.py --eboot <EBOOT_60.elf or EBOOT.elf> --out cn_menus.patch
```

The patch carries the original English bytes (the engine writes an entry only over the text it was made for), so it
is game text: build it from the player's EBOOT, never commit it. Both frame-rate EBOOTs share their read-only data.

## Reuse the CN patch's EBOOT text

The CN patch rewrote 1,252 strings of the JP 1.08 EBOOT. `pair_strings.py` finds the US string each one stands for,
through the code both builds share (see its docstring), and writes the pairs that are sure, fit the English string's
room and keep its `%`-arguments:

```
python -I tools/cn_text/pair_strings.py --us <US EBOOT.elf> --jp <JP 1.08 EBOOT.elf> --cn <CN EBOOT.elf> \
    --out review.tsv --table table.txt --us-side us_side.tsv --skip 01130374 \
    --hand translation/cn/pairs_hand.tsv [--candidates candidates.txt]
```

(decrypted EBOOTs: the JP one from update 1.08, the CN one from 美希命's PKG; never share them.) `review.tsv` and
`us_side.tsv` hold game text: keep them out of git. Copy `table.txt` under the header of `menus/50_cnpatch.txt`.
`--skip` keeps our line where their text names JP-only content. `--candidates` lists each string still unpaired with
the US strings between the same two sure pairs, to pair by reading into `pairs_hand.tsv`.

## Translate more

1. Find strings: `python -I tools/cn_text/dump_strings.py <EBOOT> 1120000 1136000 > strings.tsv` (address, byte
   length, text; `\xNN` = the US font's own codes, e.g. `\xbd` = comma, `\xbc` = quote). Player text sits in
   0x1120000–0x1135FFF.
2. Add `addr<TAB>Chinese` lines to a file in `menus/`. Chinese takes 2 bytes a character; a string may use the
   English bytes plus the zero padding before the next string. `make_patch.py` reports what does not fit.
3. Use the Chinese patch's terms (据点, 热血, 支线故事, 搭档, 地下迷宫, 指令, 通关存档, ...).
4. `make_patch.py` lists characters not yet checked. Check them:
   `tools/cn_text/charsheet.py <CN font.par> <chars file> <out prefix>` draws each CN cell above the intended
   character. Add the good ones to `font/checked.tsv`; for a wrong one, find the right cell with
   `findglyph.py <CN font.par> <chars>` (or from how the Chinese patch's own text writes it) and add it to
   `font/fixes.tsv`. Some characters are not in the font at all (导, 围): reword.

The font scripts need Python with numpy and Pillow; `cnfont.py`, `make_patch.py` and `dump_strings.py` need only the
standard library.
