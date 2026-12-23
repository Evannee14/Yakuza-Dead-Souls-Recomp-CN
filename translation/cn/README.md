# Chinese edition: menu translation

The story text, subtitles and textures come from the Chinese patch by **美希命** (built on the Japanese release),
merged into the US game's archives by `tools/cn_merge.py` and served by the translation layer. The menus are
English strings inside the US executable, which the Chinese patch never had: they are translated here and written
over the English at load time (`PS3_TEXT_PATCH`, `engine/runtime/prx/text_patch.h`), drawn with the Chinese
patch's font. The font table and the terms come from 美希命's work, used with their permission.

## Files

| Path | What |
|---|---|
| `menus/*.txt` | Our translation: `addr<TAB>Chinese`, addr = an English string's address in the US EBOOT (BLUS30826 v1.00); `\n` = line break; tags (`<Sign:D>`, `<Color:...>`, `%d`, `%s`) kept |
| `font/cnfont.tsv` | Which character each cell of the Chinese font draws, as recognized by `tools/cn_text/fontmap.py` (a guess per cell) |
| `font/checked.tsv` | Encodings checked by eye: every character the menus use |
| `font/fixes.tsv` | Corrections where the recognition was wrong |

## Build the patch

```
python -I tools/cn_text/make_patch.py --eboot <EBOOT_60.elf or EBOOT.elf> --out cn_menus.patch
```

The patch carries the original English bytes (the engine writes an entry only over the text it was made for), so it
is game text: build it from the player's EBOOT, never commit it. Both frame-rate EBOOTs share their read-only data.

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
