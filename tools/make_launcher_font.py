"""Make the launcher's Chinese faces: Noto Serif SC (SIL OFL 1.1) Regular and Bold, subset to the
characters the launcher shows (its Chinese table, launcher/src/i18n_zh.rs, and main.rs).

Run it again after changing the table:
    python tools/make_launcher_font.py [NotoSerifSC[wght].ttf]

Needs fontTools (pip install fonttools). The source font defaults to work/fonts/NotoSerifSC-VF.ttf:
https://github.com/google/fonts/raw/main/ofl/notoserifsc/NotoSerifSC%5Bwght%5D.ttf
Writes launcher/assets/NotoSerifSC-{Regular,Bold}.subset.ttf.
"""
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "work/fonts/NotoSerifSC-VF.ttf"
ASSETS = ROOT / "launcher/assets"

# printable ASCII, the punctuation and symbols the launcher's text uses in either language
chars = {chr(c) for c in range(0x20, 0x7F)}
chars |= set("·…—–‘’“”→←↑↓×○□△⚠✔✖、。，：；！？（）《》「」『』【】—～％")
for f in ("launcher/src/i18n_zh.rs", "launcher/src/main.rs"):
    chars |= {c for c in (ROOT / f).read_text(encoding="utf-8") if ord(c) > 0x7F}
text = "".join(sorted(chars))
print(f"{len(chars)} characters ({sum(1 for c in chars if 0x4E00 <= ord(c) <= 0x9FFF)} hanzi)")

for weight, name in ((400, "Regular"), (700, "Bold")):
    font = TTFont(SRC)
    font = instancer.instantiateVariableFont(font, {"wght": weight})
    opts = subset.Options()
    opts.hinting = False
    opts.name_IDs = ["*"]
    opts.name_languages = ["*"]
    opts.notdef_outline = True
    opts.layout_features = ["*"]
    sub = subset.Subsetter(opts)
    sub.populate(text=text)
    sub.subset(font)
    out = ASSETS / f"NotoSerifSC-{name}.subset.ttf"
    font.save(out)
    print(f"{out.relative_to(ROOT)}: {out.stat().st_size // 1024} KiB")
