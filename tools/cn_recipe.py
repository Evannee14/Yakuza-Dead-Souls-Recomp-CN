#!/usr/bin/env python3
"""Chinese edition: the build recipe the launcher follows to make the translation layer and the menu text patch from
the player's own files (the US disc and 美希命's CN update PKG), so the package carries no game data.

    python -I tools/cn_recipe.py --us <US USRDIR> --cn <CN USRDIR> --merged <cn_merge.py + patch_file.py output USRDIR>
                                 --eboot <US EBOOT.elf> --out <cn_build.json> [--check]

cn_merge.py needs the Japanese disc and updates 1.01-1.08 to tell what the patch changed; the recipe records only the
outcome, as steps over the US and CN files:

- a whole file taken from the CN package ("cn");
- a PARC archive rebuilt from the US one, entry by entry ("par": each named entry is the CN entry as stored, a nested
  archive rebuilt the same way, our art, or pieces of the US and CN entries ("delta", the cutscene subtitles);
  entries not named stay as in the US archive);
- a data file put together from pieces of the US and the CN file plus a few literal bytes ("delta": pointers,
  headers, the Chinese of our own tables), about 6 KB of literals in all;
- a texture with our Chinese art ("art": the operations of translation/cn/art/pieces.txt, labels included as PNG;
  `from` lines name other textures, of the US game or the patch, read when the edition is built).

Every input and output carries its SHA-1, so the launcher can tell a different disc or patch version, and check what
it built. The menus' text patch ships as our side only (guest address, Chinese bytes); the launcher reads the
English bytes from the package's EBOOT.

--check rebuilds every file from the recipe here (art through cn_art.py) and compares it with --merged.
"""
import argparse
import struct, hashlib, json, os, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "cn_text"))
import cn_merge as M   # noqa: E402
import cn_art          # noqa: E402
import make_patch      # noqa: E402

FORMAT = "dscn-build 1"
ART = cn_art.read_table(cn_art.TABLE)


def sha(b):
    return hashlib.sha1(b).hexdigest()


# ---- copy/literal encoding -------------------------------------------------------------------------

def delta(out, srcs, k=4, minlen=6):
    """out as ["s", source index, offset, length] copies and ["l", hex] literals, greedily longest match first"""
    idx = defaultdict(list)
    for si, s in enumerate(srcs):
        for i in range(len(s) - k + 1):
            l = idx[s[i:i + k]]
            if len(l) < 64:
                l.append((si, i))
    ops, lit, i, n = [], bytearray(), 0, len(out)
    while i < n:
        best = (0, 0, 0)
        for si, j in idx.get(out[i:i + k], ()):
            s, m = srcs[si], 0
            while i + m < n and j + m < len(s) and out[i + m] == s[j + m]:
                m += 1
            if m > best[0]:
                best = (m, si, j)
        if best[0] >= minlen:
            if lit:
                ops.append(["l", lit.hex()])
                lit = bytearray()
            ops.append(["s", best[1], best[2], best[0]])
            i += best[0]
        else:
            lit.append(out[i])
            i += 1
    if lit:
        ops.append(["l", lit.hex()])
    return ops


def undelta(ops, srcs):
    out = bytearray()
    for op in ops:
        if op[0] == "l":
            out += bytes.fromhex(op[1])
        else:
            out += srcs[op[1]][op[2]:op[2] + op[3]]
    return bytes(out)


# ---- art ---------------------------------------------------------------------------------------------

def art_ops(full, labels):
    out = []
    for kind, a, b, how in cn_art.ops_for(full, ART):
        if kind == "clear":
            out.append(["clear", *a])
        elif kind in ("image", "over"):
            if a not in labels:
                labels[a] = open(cn_art.label_path(a), "rb").read().hex()
            out.append([kind, a, *b])
        elif kind == "erase":
            t, g, way = how
            out.append(["erase", *a, b, t, g, way])
        elif kind == "glow":
            out.append(["glow", *a, *b])
        elif kind == "from":
            out.append(["from", a, b, how])
        elif kind == "base":
            out.append(["base", "cn"])
        elif kind == "unletter":
            out.append(["unletter", *a, "%02x%02x%02x" % b])
        elif kind == "letters":
            out.append(["letters", *a, *b] + ([how] if how is not None else []))
        elif kind in ("patch", "column", "row"):
            out.append([kind, *a, *b] + ([how] if how else []))
        elif kind in ("mono", "grey"):
            out.append([kind, a, *b, *how])
        else:
            out.append(["piece", *a, *b, how])
    return out


# ---- the recipe ------------------------------------------------------------------------------------------

class Stats(dict):
    def __missing__(self, k):
        return 0


def par_node(o, u, c, where, labels, st):
    """the entries of rebuilt archive o that differ from US archive u"""
    pu, pc = u.paths(), c.paths() if c else {}
    ent = {}
    for path, jo in o.paths().items():
        ju, jc = pu.get(path), pc.get(path)
        full = f"{where}/{path}"
        if ju is None:
            raise ValueError(f"{full}: not in the US archive")
        if o.bodies[jo] == u.bodies[ju] and o.entries[jo][:2] == u.entries[ju][:2]:
            st["entries kept"] += 1
            continue
        if jc is not None and o.bodies[jo] == c.bodies[jc] and o.entries[jo][:2] == c.entries[jc][:2]:
            ent[path] = {"t": "cn"}
            st["entries from CN"] += 1
            continue
        ob = o.plain(jo)
        if o.entries[jo][0] & 0x80000000:
            raise ValueError(f"{full}: a compressed entry that is neither the US nor the CN one")
        if ob[:4] == b"PARC":
            cp = M.nested(c, jc) if jc is not None else None
            ent[path] = {"t": "par", "e": par_node(M.Par(ob), M.nested(u, ju), cp, full, labels, st)}
            continue
        ops = art_ops(full, labels)
        if ops:
            ent[path] = {"t": "art", "ops": ops}
            st["art entries"] += 1
            continue
        # an entry put together from the US and CN entries (cutscene subtitles: the US auth.bin, the CN text)
        ops = delta(ob, [u.plain(ju), c.plain(jc) if jc is not None else b""])
        ent[path] = {"t": "delta", "ops": ops}
        st["pieced entries"] += 1
        st["literal bytes"] += sum(len(x[1]) // 2 for x in ops if x[0] == "l")
    return ent


# textures inside the EBOOT (art table sections `file: eboot/<name>`): drawn when the edition is built, from the
# player's EBOOT, and written as text patch entries (the changed blocks)
EBOOT_ART = {"eboot/boot_logo.dds": 0x013AFD44}


def eboot_dds(b, o):
    """the DDS file at offset o of an EBOOT: header and top level"""
    h, w = struct.unpack_from("<II", b, o + 12)
    bs = 8 if b[o + 84:o + 88] == b"DXT1" else 16
    return b[o:o + 128 + ((w + 3) // 4) * ((h + 3) // 4) * bs]


def make(a):
    labels, files, st = {}, [], Stats()
    for dp, _, fn in os.walk(a.merged):
        for f in sorted(fn):
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, a.merged).replace("\\", "/")
            ob = open(p, "rb").read()
            up, cp = M.find_ci(a.us, rel), M.find_ci(a.cn, rel)
            ub = open(up, "rb").read() if up else None
            cb = open(cp, "rb").read() if cp else None
            rec = {"path": rel, "us": sha(ub) if ub is not None else None,
                   "cn": sha(cb) if cb is not None else None, "out": sha(ob)}
            if cb == ob:
                rec["node"] = {"t": "cn"}
                rec["us"] = None       # not needed
                st["whole CN files"] += 1
            elif ub is not None and ob[:4] == b"PARC" and ub[:4] == b"PARC":
                rec["node"] = {"t": "par", "e": par_node(M.Par(ob), M.Par(ub), M.Par(cb) if cb else None, rel, labels, st)}
                st["archives"] += 1
            elif ub is not None and art_ops(rel, labels):
                rec["node"] = {"t": "art", "ops": art_ops(rel, labels)}
                st["art files"] += 1
            elif ub is not None:
                ops = delta(ob, [ub, cb or b""])
                rec["node"] = {"t": "delta", "ops": ops}
                st["pieced files"] += 1
                st["literal bytes"] += sum(len(x[1]) // 2 for x in ops if x[0] == "l")
            else:
                raise ValueError(f"{rel}: not on the US disc and not the CN file")
            files.append(rec)
    eboot_art = []
    elf = make_patch.Elf(a.eboot)
    for name, va in EBOOT_ART.items():
        o = elf.off(va)
        tex = eboot_dds(elf.b, o)
        eboot_art.append({"name": name, "va": f"{va:08x}", "ops": art_ops(name, labels),
                          "out": sha(cn_art.build(name, tex, None, ART, LOAD))})
        st["EBOOT textures"] += 1
    lines, bad, used, _ = make_patch.build(a.eboot)
    if bad:
        raise SystemExit(f"the menu tables have {bad} problems (make_patch.py)")
    text = [[f"{va:08x}", lines[va][1].hex()] for va in sorted(lines)]
    return {"format": FORMAT, "game": "BLUS30826",
            "credit": "Chinese translation: 美希命 (text, font, art); Chinese edition tables and labels",
            "eboot": {"note": "English bytes read from the package's EBOOT.elf / EBOOT_60.elf at each address"},
            "text": text, "labels": labels, "files": files, "eboot_art": eboot_art}, st


LOAD = None


# ---- applying it here, for --check ----------------------------------------------------------------------

def build_par(node, u, c, where):
    pu, pc = u.paths(), c.paths() if c else {}
    for path, n in node.items():
        ju = pu[path]
        full = f"{where}/{path}"
        if n["t"] == "cn":
            jc = pc[path]
            fl, size, _, _ = c.entries[jc]
            u.set_body(ju, c.bodies[jc], fl, size)
        elif n["t"] == "par":
            nu = M.nested(u, ju)
            nc = M.nested(c, pc[path]) if c and path in pc else None
            build_par(n["e"], nu, nc, full)
            u.set_body(ju, nu.write(), 0, 0)
        elif n["t"] == "delta":
            u.set_body(ju, undelta(n["ops"], [u.plain(ju), c.plain(pc[path]) if c and path in pc else b""]), 0, 0)
        else:
            u.set_body(ju, cn_art.build(full, u.plain(ju), c.plain(pc[path]) if c and path in pc else None, ART), 0, 0)
    return u


def apply_file(rec, ub, cb):
    n = rec["node"]
    if n["t"] == "cn":
        return cb
    if n["t"] == "par":
        return build_par(n["e"], M.Par(ub), M.Par(cb) if cb else None, rec["path"]).write()
    if n["t"] == "art":
        return cn_art.build(rec["path"], ub, cb, ART, LOAD)
    return undelta(n["ops"], [ub, cb or b""])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--us", required=True)
    ap.add_argument("--cn", required=True)
    ap.add_argument("--merged", required=True)
    ap.add_argument("--eboot", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--karaoke", help="the folder cn_merge.py --karaoke read (the minigame's lyric pictures)")
    a = ap.parse_args()
    if a.karaoke:
        print(f"karaoke: {cn_art.add_karaoke(ART, a.karaoke)} lyric pictures from {a.karaoke}")
    global LOAD
    LOAD = M.art_loader(a.us, a.cn)
    r, st = make(a)
    with open(a.out + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(r, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(a.out + ".tmp", a.out)
    print(f"{a.out}: {len(r['files'])} files, {len(r['text'])} text entries, {len(r['labels'])} labels, "
          f"{os.path.getsize(a.out)} bytes; " + ", ".join(f"{k} {v}" for k, v in st.items()))
    if a.check:
        bad = 0
        for rec in r["files"]:
            up, cp = M.find_ci(a.us, rec["path"]), M.find_ci(a.cn, rec["path"])
            ub = open(up, "rb").read() if up else None
            cb = open(cp, "rb").read() if cp else None
            if sha(apply_file(rec, ub, cb)) != rec["out"]:
                print(f"  {rec['path']}: rebuilt differently")
                bad += 1
        print("check:", "all files rebuilt exactly" if not bad else f"{bad} files differ")
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
