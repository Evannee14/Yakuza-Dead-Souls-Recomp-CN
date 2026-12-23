"""Dump strings (NUL-terminated, >= 3 chars, mostly printable ASCII) from a PS3 ELF's loaded segments, with guest
addresses: dump_strings.py <elf> <lo hex> <hi hex> > out.tsv  (columns: addr, byte length, text).
Text: newlines as \\n, other bytes >= 0x80 (the US font's own codes, e.g. 0xBD = comma) as \\xNN. A string starts
after a NUL or at a 4-byte boundary (strings follow pointers in the menu tables)."""
import struct, sys
def segs(b):
    phoff = struct.unpack_from('>Q', b, 0x20)[0]; n = struct.unpack_from('>H', b, 0x38)[0]
    for i in range(n):
        t, fl, off, va, pa, fs, ms, al = struct.unpack_from('>IIQQQQQQ', b, phoff + i*56)
        if t == 1: yield va, off, fs
def ok(c): return 0x20 <= c < 0x7f or c == 10 or c >= 0x80
def esc(bs):
    out = bytearray()
    for c in bs:
        if c == 10: out += b'\\n'
        elif c == 0x5c: out += b'\\\\'
        elif c >= 0x80: out += b'\\x%02x' % c
        else: out.append(c)
    return bytes(out)
def main():
    b = open(sys.argv[1], 'rb').read(); lo, hi = int(sys.argv[2], 16), int(sys.argv[3], 16)
    out = sys.stdout.buffer
    for va, off, fs in segs(b):
        a, e = max(lo, va), min(hi, va + fs)
        i = a
        while i < e:
            j = i
            while j < e and ok(b[off + j - va]): j += 1
            if j < e and b[off + j - va] == 0:
                starts = []
                if i == va or b[off + i - va - 1] == 0: starts.append(i)
                k = (i + 3) & ~3
                if not starts and j - k >= 3: starts.append(k)
                for s in starts:
                    t = b[off + s - va:off + j - va]
                    asc = sum(0x20 <= c < 0x7f for c in t)
                    if (len(t) >= 3 or (len(t) == 2 and t.isalpha())) and asc >= 0.9 * len(t) and t[0] < 0x80:
                        out.write(b'%08x\t%d\t' % (s, len(t)) + esc(t) + b'\n')
            i = j + 1
main()
