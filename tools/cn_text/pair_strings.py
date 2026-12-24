"""Pair the US EBOOT's English strings with 美希命's Chinese ones (CN patch, built on the JP 1.08 EBOOT).

    python -I pair_strings.py --us <US EBOOT.elf> --jp <JP 1.08 EBOOT.elf> --cn <CN EBOOT.elf> --out <review.tsv>
                              [--table <out.txt>] [--us-side <out.tsv>] [--skip addr,...] [--lo 0x1100000]

1. JP -> CN, by address. The CN EBOOT is the JP 1.08 one with its strings rewritten: in place, or, when longer,
   moved to a segment the patch adds (0x1720000) with the pointers to them redirected.
2. JP <-> US, by the code that uses them. Both EBOOTs are builds of the same source: the code is cut into pieces at
   every blr/bctr, each piece hashed without immediates and branch offsets, and the two piece sequences aligned
   (difflib). In every matched piece, the address each instruction computes (lis+addi/load, TOC loads, TOC
   base+offset) is followed on both sides: a string, a pointer slot to a string, or a table base whose words at
   the same offsets are walked (pointers to strings vote, pointers into data are followed). Votes: 10 for code,
   3 for a table entry, 1 for the order of the pointer slots between identical ASCII anchors, 2 for a string
   with no vote yet between two code pairs, when both sides hold the same number of text strings there.
   A pair is kept when each side is the other's best, the CN text fits the US string's room (make_patch.py) and
   takes its %-specifiers in the same order; a different <Sign:..> icon or line count is only noted.

Output: a review TSV (game text: keep it out of git); --table writes `us_addr<TAB>Chinese` lines for the kept
pairs (the format make_patch.py reads); --us-side lists every English string the US code uses, and whether our
menu tables or the CN pairs cover it. Characters whose glyph is not known (checked.tsv, or a kept JIS glyph) are
written as {xxxx}, the raw font code, which cnfont.enc passes through.
"""
import argparse
import glob
import array
import bisect
import collections
import difflib
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cnfont  # noqa: E402
from make_patch import string_room  # noqa: E402

TABLES = os.path.normpath(os.path.join(HERE, "..", "..", "translation", "cn"))


class Elf:
    def __init__(self, path):
        self.b = open(path, "rb").read()
        b = self.b
        ph, n = struct.unpack_from(">Q", b, 0x20)[0], struct.unpack_from(">H", b, 0x38)[0]
        self.segs = []
        for i in range(n):
            t, fl, off, va, pa, fs, ms, al = struct.unpack_from(">IIQQQQQQ", b, ph + i * 56)
            if t == 1 and fs:
                self.segs.append((va, off, fs, fl))

    def off(self, va):
        for v, o, fs, _ in self.segs:
            if v <= va < v + fs:
                return o + va - v
        return None

    def cstr(self, va, limit=4096):
        o = self.off(va)
        if o is None:
            return None
        e = self.b.find(b"\0", o, o + limit)
        return self.b[o:e] if e >= 0 else None


def sjis_ok(t):
    """valid Shift-JIS, or UTF-8 (the JP EBOOT keeps the system dialogs' text in UTF-8)"""
    for enc in ("cp932", "utf-8"):
        try:
            t.decode(enc)
            return True
        except UnicodeDecodeError:
            pass
    return False


def is_utf8_text(b):
    """UTF-8 with multi-byte characters (CN system-dialog text), not CN-font Shift-JIS"""
    if not any(c >= 0xE0 for c in b):
        return False
    try:
        t = b.decode("utf-8")
    except UnicodeDecodeError:
        return False
    # every non-ASCII character CJK, kana, full-width or common punctuation (CN-font bytes can decode by chance)
    return all(ord(c) < 0x80 or 0x2000 <= ord(c) < 0x2070 or 0x3000 <= ord(c) < 0x3100 or 0x4E00 <= ord(c) < 0xA000
               or 0xFF00 <= ord(c) < 0xFFF0 or c in "®©™" for c in t)


def textish(t, jp):
    """printable ASCII, line breaks, tabs, and (JP) valid Shift-JIS, (US) the font's high codes"""
    if not t:
        return False
    for c in t:
        if not (0x20 <= c < 0x7F or c in (9, 10) or c >= 0x80):
            return False
    return sjis_ok(t) if jp and any(c >= 0x80 for c in t) else True


def strings(elf, lo, jp):
    """[(addr, bytes)] in address order: NUL-terminated runs that start after a NUL, or on a 4-byte boundary
    after pointer data (the menu tables)"""
    out = []
    for va, off, fs, fl in elf.segs:
        a = max(lo, va)
        if a >= va + fs:
            continue
        seg = elf.b[off + a - va:off + fs]
        pos = 0
        for chunk in seg.split(b"\0"):
            s = a + pos
            pos += len(chunk) + 1
            if not chunk:
                continue
            if textish(chunk, jp):
                out.append((s, chunk))
                continue
            k = (s + 3) & ~3          # text after pointer bytes: from the first 4-byte boundary that works
            while k < s + len(chunk):
                t = chunk[k - s:]
                if len(t) >= 2 and textish(t, jp) and 0x20 <= t[0] < 0x7F or (len(t) >= 2 and t[0] >= 0x81 and textish(t, jp) and jp):
                    out.append((k, t))
                    break
                k += 4
    return out


def is_english(t):
    """looks like player-facing English (not an identifier, path or format string)"""
    if any(c >= 0x80 for c in t):
        return True
    s = t.decode("latin-1")
    if " " in s or "\n" in s:
        return bool(re.search(r"[A-Za-z]{2}", s)) and not re.search(r"[\\/]\w|\w\.\w{2,4}\b|_\w", s)
    # one word: Capitalised or lower-case, maybe with final punctuation ("Kiryu", "yen", "Pts.", "OK", "No!")
    return bool(re.fullmatch(r"(?:[A-Z][a-z']+|[a-z']{2,}|[A-Z]{2,3})[.!?:]*", s))


FMT = re.compile(rb"%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z%]")
SIGN = re.compile(rb"<[A-Za-z]+:[^>]*>")


def checks(us, cn):
    """(blocking, notes): the CN text must take the US string's printf arguments in the same order; a different
    button icon or line count is only noted"""
    block, notes = [], []
    if FMT.findall(us) != FMT.findall(cn):
        block.append("format")
    if sorted(SIGN.findall(us)) != sorted(SIGN.findall(cn)):
        notes.append("signs")
    if us.count(b"\n") != cn.count(b"\n"):
        notes.append("lines %d/%d" % (us.count(b"\n"), cn.count(b"\n")))
    return block, notes


def cn_side(jp, cn, lo):
    """{jp_addr: (cn bytes, how)} for every JP string the CN EBOOT changed"""
    out = {}
    jstr = strings(jp, lo, True)
    jaddr = {a for a, _ in jstr}
    for a, t in jstr:
        c = cn.cstr(a)
        if c is not None and c != t:
            out[a] = (c, "inplace")
    # redirected pointers: a 32-bit word that held a JP string address now holds another one
    for va, off, fs, fl in jp.segs:
        co = cn.off(va)
        if co is None:
            continue
        b, cb = jp.b, cn.b
        for o in range(off, off + fs - 3, 4):
            w = struct.unpack_from(">I", b, o)[0]
            if w in jaddr:
                nw = struct.unpack_from(">I", cb, co + (o - off))[0]
                if nw != w:
                    c = cn.cstr(nw)
                    if c:
                        out[w] = (c, "pointer")
    # swapped at run time: the CN patch turned the first instruction of a draw function into a branch to a cave
    # that walks a list of {original, replacement, next} nodes and, when the string argument (r4) equals an
    # original by content, draws the replacement. The JP strings stay as they were, so match them by content.
    for a, t in jstr:
        if a not in out:
            r = swaps(cn).get(t)
            if r:
                out[a] = (r, "swap")
    return out


_swaps = {}


def swaps(cn):
    """{original bytes: replacement bytes} from the CN EBOOT's string-swap cave, {} when there is none"""
    if id(cn) in _swaps:
        return _swaps[id(cn)]
    out = {}
    for va, off, fs, fl in cn.segs:
        if not fl & 1:  # code segments only
            continue
        for o in range(off, off + fs - 12, 4):
            # lis r6,hi / ori r6,r6,lo / cmpwi r6,0: the cave loading its list head
            w1, w2, w3 = struct.unpack_from(">III", cn.b, o)
            if w1 >> 16 == 0x3CC0 and w2 >> 16 == 0x60C6 and w3 == 0x2C060000:
                node = (w1 & 0xFFFF) << 16 | (w2 & 0xFFFF)
                seen = set()
                while node and node not in seen and cn.off(node) is not None:
                    seen.add(node)
                    no = cn.off(node)
                    orig, repl, node = struct.unpack_from(">III", cn.b, no)
                    a, b = cn.cstr(orig), cn.cstr(repl)
                    if a and b:
                        out[a] = b
    _swaps[id(cn)] = out
    return out


def cn_text(b):
    """CN-font bytes -> table text: a character where its glyph is known (checked by eye, or a kept JIS glyph), else
    the raw code as {xxxx}; UTF-8 text (system dialogs) as it is"""
    if is_utf8_text(b):
        return b.decode("utf-8").replace("\n", "\\n")
    out, i = [], 0
    while i < len(b):
        c = b[i]
        if (0x81 <= c <= 0x9F or 0xE0 <= c <= 0xFC) and i + 1 < len(b):
            code = b[i:i + 2]
            ch = cnfont.dec(code)
            try:
                same = ch in cnfont.CHECKED or code.decode("cp932") == ch    # checked, or a kept JIS glyph
            except UnicodeDecodeError:
                same = False
            out.append(ch if same else "{%s}" % code.hex())
            i += 2
        else:
            out.append("\\n" if c == 10 else chr(c))
            i += 1
    return "".join(out)


def show(t, jp):
    s = (t.decode("utf-8") if is_utf8_text(t) else t.decode("cp932", "replace")) if jp else "".join(chr(c) if c < 0x80 else "\\x%02x" % c for c in t)
    return s.replace("\n", "\\n").replace("\t", " ")


def word(elf, t):
    o = elf.off(t)
    return struct.unpack_from(">I", elf.b, o)[0] if o is not None and o + 4 <= len(elf.b) else None


def slots(elf, addrs):
    """[(loc, target)]: every 4-byte word in the loaded image whose value is one of addrs, in address order"""
    out = []
    for va, off, fs, fl in elf.segs:
        a = array.array("I", elf.b[off:off + (fs // 4) * 4])
        if sys.byteorder == "little":
            a.byteswap()
        out += [(va + 4 * i, x) for i, x in enumerate(a) if x in addrs]
    return out


BLR = (0x4E800020, 0x4E800420)
DFORM = set(range(7, 16)) | set(range(24, 30)) | set(range(32, 56)) | {58, 62}


def code_words(elf, code_end):
    va, off, fs, fl = elf.segs[0]
    n = (min(code_end, va + fs) - va) // 4
    a = array.array("I", elf.b[off:off + 4 * n])
    if sys.byteorder == "little":
        a.byteswap()
    return va, a


def norm(x):
    op = x >> 26
    if op == 18:
        return x & 0xFC000003
    if op == 16 or op in DFORM:
        return x & 0xFFFF0000
    return x


def chunks(words):
    """[(start index, length, hash)]: the code cut after every blr/bctr, each piece hashed without its
    immediates and branch offsets"""
    out, s = [], 0
    for i, x in enumerate(words):
        if x in BLR:
            out.append((s, i + 1 - s, hash(tuple(norm(y) for y in words[s:i + 1]))))
            s = i + 1
    return out


def code_map(jp, us, code_end):
    """[(jp index, us index)] of instructions in code pieces both builds have unchanged, plus the bases"""
    jv, jw = code_words(jp, code_end)
    uv, uw = code_words(us, code_end)
    jc, uc = chunks(jw), chunks(uw)
    sm = difflib.SequenceMatcher(None, [h for _, _, h in jc], [h for _, _, h in uc], autojunk=False)
    pairs = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                (sj, n, _), (su, _, _) = jc[i1 + k], uc[j1 + k]
                pairs += [(sj + d, su + d) for d in range(n)]
    return (jv, jw), (uv, uw), pairs, len(jc), len(uc)


def addr_uses(elf, words, va):
    """{instruction index: address it computes}: lis+addi, lis+load/store displacement, TOC loads and
    TOC base + addi/displacement (the register is followed within a basic block)"""
    b = elf.b
    entry = struct.unpack_from(">Q", b, 0x18)[0]
    toc = struct.unpack_from(">I", b, elf.off(entry) + 4)[0]

    def word(t):
        o = elf.off(t)
        return struct.unpack_from(">I", b, o)[0] if o is not None and o + 4 <= len(b) else None

    reg, out = {}, {}
    for i, x in enumerate(words):
        op, rt, ra = x >> 26, (x >> 21) & 31, (x >> 16) & 31
        si = ((x & 0xFFFF) ^ 0x8000) - 0x8000
        if op == 15 and ra == 0:
            reg[rt] = (x & 0xFFFF) << 16
            continue
        if op in (32, 58) and ra == 2:
            out[i] = (toc + si) & 0xFFFFFFFF
            reg[rt] = word(toc + si)
            continue
        if op == 14 and reg.get(ra) is not None:
            out[i] = reg[rt] = (reg[ra] + si) & 0xFFFFFFFF
            continue
        if op in DFORM and op >= 32 and reg.get(ra) is not None:
            out[i] = (reg[ra] + si) & 0xFFFFFFFF
            if op < 36:
                reg[rt] = word(out[i]) if op == 32 else None
            continue
        if op in (16, 18, 19):
            reg = {}
        else:
            reg.pop(rt, None)
    return out


def increasing(pairs):
    """the longest run of pairs (sorted by their first item) whose second items increase"""
    tails, tail_i, prev = [], [], [None] * len(pairs)
    for i, (_, u) in enumerate(pairs):
        k = bisect.bisect_left(tails, u)
        if k == len(tails):
            tails.append(u)
            tail_i.append(i)
        else:
            tails[k], tail_i[k] = u, i
        prev[i] = tail_i[k - 1] if k else None
    out, i = [], tail_i[-1] if tail_i else None
    while i is not None:
        out.append(pairs[i])
        i = prev[i]
    return out[::-1]


def null_text_id(jp, us, jslot_of, ja):
    """the JP string sits in an {ID, text} table whose US copy keeps the ID with a null text pointer"""
    for loc in jslot_of.get(ja, ()):
        for d in (-4, 4):
            idw = word(jp, loc + d)
            if idw and idw > 0xFFFF and not 0x10000 <= idw < 0x2000000:
                pat = struct.pack(">II", idw, 0) if d < 0 else struct.pack(">II", 0, idw)
                if us.b.find(pat) >= 0:
                    return True
    return False


def write_candidates(path, rows, mono, jtext, utext, jstr, ustr, us, jp, jslot):
    """blocks between two sure pairs: the CN strings there (unpaired ones marked ?, paired ones with their US
    address) and the US English strings there, numbered; a long US side is cut to a window around where the
    unpaired strings should fall"""
    jslot_of = {}
    for loc, t in jslot.items():
        jslot_of.setdefault(t, []).append(loc)
    byj = {int(r[1], 16): r for r in rows}
    unp = {ja for ja, r in byj.items() if r[3] == "unpaired"}
    nulls = {ja for ja in unp if null_text_id(jp, us, jslot_of, ja)}
    out, n = [], 0
    for (j1, u1), (j2, u2) in zip(mono, mono[1:]):
        jj = jtext[bisect.bisect_right(jtext, j1):bisect.bisect_left(jtext, j2)]
        todo = [k for k, ja in enumerate(jj) if ja in unp and ja not in nulls]
        if not todo:
            continue
        uu = utext[bisect.bisect_right(utext, u1):bisect.bisect_left(utext, u2)]
        if not uu:
            continue
        keep = set(range(len(uu)))
        if len(uu) > 40:        # where each unpaired string should fall, by its rank between the anchors
            keep = set()
            for k in todo:
                c = round(k * len(uu) / len(jj))
                keep.update(range(max(0, c - 12), min(len(uu), c + 13)))
        n += 1
        out.append("## %d  JP %08x..%08x  US %08x..%08x" % (n, j1, j2, u1, u2))
        for k in range(min(todo), max(todo) + 1):
            ja = jj[k]
            r = byj.get(ja)
            if r:
                mark = "?" if ja in unp and ja not in nulls else ("=" + r[0] if r[0] else "-")
                out.append("  %08x %-9s %s" % (ja, mark, r[9]))
        last = -2
        for i in sorted(keep):
            if i != last + 1:
                out.append("    ...")
            out.append("    %08x %s" % (uu[i], show(ustr[uu[i]], False)[:90]))
            last = i
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    print("candidates: %d blocks; %d unpaired CN strings (%d more in {ID, text} tables the US build left empty)" % (
        n, len(unp) - len(nulls), len(nulls)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--us", required=True)
    ap.add_argument("--jp", required=True)
    ap.add_argument("--cn", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--table")
    ap.add_argument("--table-utf8", help="the UTF-8 (system dialog) pairs, `# encoding: utf-8` table")
    ap.add_argument("--hand", help="pairs made by hand: jp_addr<TAB>us_addr lines, us_addr - = no pair (translation/cn/pairs_hand.tsv)")
    ap.add_argument("--candidates", help="for pairing by hand: each unpaired CN string with the US strings near it")
    ap.add_argument("--skip", default="", help="US addresses (comma-separated) left out of the table")
    ap.add_argument("--us-side", help="every English string the US build uses, with its status")
    ap.add_argument("--lo", type=lambda x: int(x, 0), default=0x1100000)
    a = ap.parse_args()
    us, jp, cn = Elf(a.us), Elf(a.jp), Elf(a.cn)

    cnmap = cn_side(jp, cn, a.lo)
    jstr, ustr = dict(strings(jp, a.lo, True)), dict(strings(us, a.lo, False))
    js, us_ = slots(jp, jstr), slots(us, ustr)
    jslot, uslot = dict(js), dict(us_)

    # votes[jp string][us string] = [weight, how]
    votes = {}

    def vote(tj, tu, how, w=1):
        v = votes.setdefault(tj, {}).setdefault(tu, [0, how])
        v[0] += w

    # 1. matched code: the same instruction computes the JP and the US address
    (jv, jw), (uv, uw), cpairs, njc, nuc = code_map(jp, us, a.lo)
    ju, uu = addr_uses(jp, jw, jv), addr_uses(us, uw, uv)
    nt, bases = 0, []
    ro = lambda e: (a.lo, max(v + fs for v, o, fs, fl in e.segs))   # data with file bytes (not .bss)
    (jlo, jhi), (ulo, uhi) = ro(jp), ro(us)
    for ij, iu in cpairs:
        tj, tu = ju.get(ij), uu.get(iu)
        if tj is None or tu is None:
            continue
        if tj in jstr and tu in ustr:
            vote(tj, tu, "code", 10)
        elif tj in jslot and tu in uslot:
            vote(jslot[tj], uslot[tu], "code-slot", 10)
        elif jlo <= tj < jhi and ulo <= tu < uhi:
            bases.append((tj, tu))
    # tables and structs: string pointers at the same offset from both bases; pointers to other data at the
    # same offset are followed (tables of tables), each base pair once
    seen = set()
    bases = collections.deque(bases)
    while bases:
        tj, tu = bases.popleft()
        if (tj, tu) in seen or len(seen) > 400000:
            continue
        seen.add((tj, tu))
        gap, d = 0, 0
        while d < 0x4000 and gap < 0x40:
            wj, wu = word(jp, tj + d), word(us, tu + d)
            if wj is None or wu is None:
                break
            hit = False
            if wj in jstr and wu in ustr:
                vote(wj, wu, "table", 3)
                nt += 1
                hit = True
            elif jlo <= wj < jhi and ulo <= wu < uhi and (wj, wu) not in seen:
                bases.append((wj, wu))
                hit = True
            gap = 0 if hit else gap + 4
            d += 4
    # 2. weak: the pointer slots' order (anchored on identical ASCII strings)
    anchor = lambda t: all(c < 0x80 for c in t) and not is_english(t)
    jtok = [jstr[t] if anchor(jstr[t]) else ("J", i) for i, (_, t) in enumerate(js)]
    utok = [ustr[t] if anchor(ustr[t]) else ("U", i) for i, (_, t) in enumerate(us_)]
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, jtok, utok, autojunk=False).get_opcodes():
        jj = [k for k in range(i1, i2) if not isinstance(jtok[k], bytes)]
        uu_ = [k for k in range(j1, j2) if not isinstance(utok[k], bytes)]
        if op == "replace" and jj and len(jj) == len(uu_):
            for kj, ku in zip(jj, uu_):
                vote(js[kj][1], us_[ku][1], "order", 1)
    print("code pieces JP %d, US %d; instructions matched %d; table bases %d, string pointers walked %d" % (njc, nuc, len(cpairs), len(seen), nt))

    # 3. between sure pairs: strings lie in the same order in both builds' read-only data, so between two
    # consecutive code pairs (mutual best, in order on both sides) equal counts of text strings pair in order
    jbest = {tj: max(d.items(), key=lambda kv: kv[1][0]) for tj, d in votes.items()}
    ubest0 = {}
    for tj, (tu, (n, how)) in jbest.items():
        if n > ubest0.get(tu, (0, None))[0]:
            ubest0[tu] = (n, tj)
    sure = sorted((tj, tu) for tj, (tu, (n, how)) in jbest.items()
                  if how.startswith("code") and ubest0[tu][1] == tj)
    mono = increasing(sure)       # drop pairs out of order on the US side
    jl, ul = sorted(jstr), sorted(ustr)
    jtext = [t for t in jl if not all(c < 0x80 for c in jstr[t])]
    utext = [t for t in ul if is_english(ustr[t])]
    nb = 0
    for (j1, u1), (j2, u2) in zip(mono, mono[1:]):
        jj = jtext[bisect.bisect_right(jtext, j1):bisect.bisect_left(jtext, j2)]
        uu_ = utext[bisect.bisect_right(utext, u1):bisect.bisect_left(utext, u2)]
        if jj and len(jj) == len(uu_) and len(jj) <= 12:
            for tj, tu in zip(jj, uu_):
                if tj not in votes:
                    vote(tj, tu, "between", 2)
                    nb += 1
    print("sure pairs %d (in order %d); paired between them %d" % (len(sure), len(mono), nb))

    refused = set()
    if a.hand:      # by hand, read by meaning: outvotes everything
        for line in open(a.hand, encoding="utf-8"):
            if line.strip() and not line.startswith("#"):
                tj, tu = line.split()[:2]
                if tu == "-":       # read and refused: no US string means this
                    refused.add(int(tj, 16))
                else:
                    vote(int(tj, 16), int(tu, 16), "hand", 1000)

    nref = {}
    for _, t in js:
        nref[t] = nref.get(t, 0) + 1
    # the best JP string for each US string, over all votes: a pair must be each other's best
    ubest = {}
    for tj, d in votes.items():
        for tu, (n, how) in d.items():
            if n > ubest.get(tu, (0, None))[0]:
                ubest[tu] = (n, tj)
    rows, best, stats = [], {}, {}
    for jaddr in sorted(cnmap):
        c, how_cn = cnmap[jaddr]
        jt = jstr.get(jaddr) or jp.cstr(jaddr)
        cands = [] if jaddr in refused else sorted(votes.get(jaddr, {}).items(), key=lambda kv: -kv[1][0])
        if not cands:
            rows.append(("", "%08x" % jaddr, how_cn, "unpaired", "", "", "0/%d" % nref.get(jaddr, 0), "",
                         show(jt, True), cn_text(c)))
            stats["unpaired"] = stats.get("unpaired", 0) + 1
            continue
        uaddr, (n, how) = cands[0]
        ut = ustr[uaddr]
        block, notes = checks(ut, c)
        if len(cands) > 1:
            notes.append("split %s" % "/".join(str(v[0]) for _, v in cands))
        if ubest[uaddr][1] != jaddr:
            block.append("us prefers %08x" % ubest[uaddr][1])
        room = string_room(us.b, us.off(uaddr))
        if len(c) > room:
            block.append("too long %d/%d" % (len(c), room))
        grade = "check" if block else "ok"
        stats[grade] = stats.get(grade, 0) + 1
        if grade == "ok" and "%08x" % uaddr not in a.skip.split(","):
            best[uaddr] = (n, c)
        rows.append(("%08x" % uaddr, "%08x" % jaddr, how_cn, how, ",".join(block), ",".join(notes),
                     "%d/%d" % (n, nref.get(jaddr, 0)), show(ut, False), show(jt, True), cn_text(c)))

    # a JP line shared by several US copies (the mahjong opponents' lines): every US string whose best JP string
    # is a hand pair, or each other's best, gets its text too
    for tu, (n, tj) in ubest.items():
        if tu in best or tj not in cnmap or tj in refused or "%08x" % tu in a.skip.split(","):
            continue
        how = votes[tj][tu][1]
        if how != "hand" and max(votes[tj].items(), key=lambda kv: kv[1][0])[0] != tu:
            continue
        c = cnmap[tj][0]
        if not checks(ustr[tu], c)[0] and len(c) <= string_room(us.b, us.off(tu)):
            best[tu] = (n, c)
            stats["ok, shared"] = stats.get("ok, shared", 0) + 1

    with open(a.out, "w", encoding="utf-8") as f:
        f.write("us_addr\tjp_addr\tcn_how\tpair_how\tblock\tnotes\tvotes\tenglish\tjapanese\tchinese\n")
        for r in sorted(rows, key=lambda r: (r[0] == "", r[0] or r[1])):
            f.write("\t".join(r) + "\n")
    if a.candidates:
        write_candidates(a.candidates, rows, mono, jtext, utext, jstr, ustr, us, jp, jslot)
    if a.table:
        with open(a.table, "w", encoding="utf-8") as f:
            f.write("# us_addr<TAB>Chinese: 美希命's CN patch text, paired to the US EBOOT by pair_strings.py\n")
            f.write("".join("%08x\t%s\n" % (u, cn_text(best[u][1])) for u in sorted(best)
                            if not is_utf8_text(best[u][1])))
    if a.table_utf8:
        with open(a.table_utf8, "w", encoding="utf-8", newline="\n") as f:
            f.write("# encoding: utf-8\n# us_addr<TAB>text: 美希命's CN patch text for the system dialogs (UTF-8, drawn by the "
                    "engine's overlay), paired by pair_strings.py\n")
            f.write("".join("%08x\t%s\n" % (u, best[u][1].decode("utf-8").replace("\n", "\\n")) for u in sorted(best)
                            if is_utf8_text(best[u][1])))
    print("strings: JP %d, US %d; slots JP %d, US %d; CN changed %d JP strings" % (
        len(jstr), len(ustr), len(js), len(us_), len(cnmap)))
    print("CN strings: " + ", ".join("%s %d" % kv for kv in sorted(stats.items())))

    # the US side: every English string the US build refers to (a pointer, or an address the code computes)
    used = {t for _, t in us_} | {t for t in uu.values() if t in ustr}
    eng = sorted(t for t in used if is_english(ustr[t]))
    menus = set()
    for p in glob.glob(os.path.join(TABLES, "*", "*.txt")):
        for line in open(p, encoding="utf-8"):
            if line[:1] not in ("#", "\n") and "\t" in line and os.path.basename(os.path.dirname(p)) == "menus":
                menus.add(int(line.split("\t")[0], 16))
    st = {}
    if a.us_side:
        f = open(a.us_side, "w", encoding="utf-8")
        f.write("us_addr\tstatus\tenglish\tchinese\n")
    for u in eng:
        k = ("menus+cn" if u in best else "menus") if u in menus else ("cn" if u in best else "missing")
        st[k] = st.get(k, 0) + 1
        if a.us_side:
            f.write("%08x\t%s\t%s\t%s\n" % (u, k, show(ustr[u], False), cn_text(best[u][1]) if u in best else ""))
    print("US English strings in use: %d (" % len(eng) + ", ".join("%s %d" % kv for kv in sorted(st.items())) + ")")


if __name__ == "__main__":
    main()
