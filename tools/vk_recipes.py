# Usage: python3 -I tools/vk_recipes.py <pipelines.rcp>...   |   python3 -I tools/vk_recipes.py diff <A.rcp> <B.rcp>
# pipelines.rcp reader (vk_pipe_async.inc vk_pw_rec): header, contexts, and which fields
# make recipes of the same shader pair differ.
import struct, sys, collections
RS = ("alpha_test_enable alpha_func alpha_ref_raw alpha_ref_format blend_enable sf_rgb df_rgb sf_a df_a eq_rgb eq_a "
      "depth_test depth_write depth_func cull_enable cull_face front_face color_mask color_mask_mrt blend_mrt rt_fp16 "
      "stencil_enable stencil_two_sided s_func s_func_mask s_write_mask s_fail s_zfail s_zpass bs_func bs_fail bs_zfail bs_zpass").split()
TAIL = "nslots stride rt_count sblend fbf_in topo vk_idx neg".split()
def load(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'PS3RVKRC', d[:8]
    ver, rsz, ssz, n, run = struct.unpack('<5I', d[8:28])
    assert ssz == 4 * len(RS), ssz
    recs = []
    for i in range(n):
        r = d[48 + i * rsz: 48 + (i + 1) * rsz]
        vs, fs = r[0:16], r[16:32]
        rs = struct.unpack('<%dI' % len(RS), r[32:32 + ssz])
        o = 32 + ssz
        tail = struct.unpack('<8I', r[o:o + 32]); last = struct.unpack('<I', r[o + 32:o + 36])[0]
        ctx = struct.unpack('<Q', r[rsz - 8:rsz])[0]
        f = dict(zip(RS, rs)); f.update(zip(TAIL, tail))
        f['fi'] = f['rt_count'] >> 8; f['rt_count'] &= 0xFF
        recs.append(dict(vs=vs, fs=fs, f=f, last=last, ctx=ctx))
    return dict(ver=ver, rsz=rsz, n=n, run=run, recs=recs)
IGN = {'alpha_test_enable', 'alpha_func', 'alpha_ref_raw', 'alpha_ref_format', 'rt_fp16'}   # not in vk_pw_hash
def ident(r, drop=()):
    return (r['vs'], r['fs'], r['ctx'], tuple((k, v) for k, v in sorted(r['f'].items()) if k not in IGN and k not in drop))
def report(path):
    R = load(path); recs = R['recs']
    print(f"{path}\n  version {R['ver']}, record {R['rsz']} bytes, {R['n']} recipes, run {R['run']}")
    ctxs = collections.Counter(r['ctx'] for r in recs)
    print("  contexts:", ", ".join(f"{c:016x} x{n}" for c, n in ctxs.most_common()))
    runs = collections.Counter(R['run'] - r['last'] for r in recs)
    print("  runs since last used:", ", ".join(f"{k}:{v}" for k, v in sorted(runs.items())[:12]))
    groups = collections.defaultdict(list)
    for r in recs: groups[(r['vs'], r['fs'], r['ctx'])].append(r)
    sizes = collections.Counter(min(len(g), 64) for g in groups.values())
    print(f"  shader pairs: {len(groups)}; recipes per pair:", ", ".join(f"{k}:{v}" for k, v in sorted(sizes.items())[:16]))
    # a field "varies" in a pair when two recipes of the pair differ in it and in nothing else
    alone = collections.Counter(); anyv = collections.Counter()
    keys = [k for k in RS + TAIL + ['fi'] if k not in IGN]
    for g in groups.values():
        if len(g) < 2: continue
        for k in keys:
            if len({r['f'][k] for r in g}) > 1: anyv[k] += 1
        for k in keys:
            seen = collections.Counter(ident(r, (k,)) for r in g)
            alone[k] += sum(v - 1 for v in seen.values() if v > 1)
    print("  recipes that differ from another of their pair in ONE field only:")
    for k, v in alone.most_common():
        if v: print(f"    {k:18s} {v:6d}   (pairs where it varies at all: {anyv[k]})")
    return R
if __name__ == "__main__" and sys.argv[1:2] != ["diff"]:
    for p in sys.argv[1:]: report(p)

def diff(pa, pb):
    """recipes of B that A lacks: a shader pair A never had, or which fields differ from A's
    nearest recipe of the same pair (contexts compared apart)"""
    A, B = load(pa)['recs'], load(pb)['recs']
    ia = {ident(r) for r in A}
    ia_noctx = {ident(r)[:2] + ident(r)[3:] for r in A}
    pairs = collections.defaultdict(list)
    for r in A: pairs[(r['vs'], r['fs'])].append(r)
    ctxa = collections.Counter(r['ctx'] for r in A)
    print(f"A {pa}: {len(A)} recipes, contexts {dict((f'{c:016x}', n) for c, n in ctxa.items())}")
    ctxb = collections.Counter(r['ctx'] for r in B)
    print(f"B {pb}: {len(B)} recipes, contexts {dict((f'{c:016x}', n) for c, n in ctxb.items())}")
    keys = [k for k in RS + TAIL + ['fi'] if k not in IGN]
    same = only_ctx = newpair = 0; field = collections.Counter(); nfields = collections.Counter()
    for r in B:
        if ident(r) in ia: same += 1; continue
        if ident(r)[:2] + ident(r)[3:] in ia_noctx: only_ctx += 1; continue
        g = pairs.get((r['vs'], r['fs']))
        if not g: newpair += 1; continue
        best = min(g, key=lambda a: sum(a['f'][k] != r['f'][k] for k in keys))
        d = [k for k in keys if best['f'][k] != r['f'][k]]
        nfields[len(d)] += 1
        for k in d: field[k] += 1
    print(f"B's recipes: {same} also in A, {only_ctx} in A under another context only, "
          f"{newpair} with a shader pair A never had, {sum(nfields.values())} a known pair with other values")
    print("  fields that differ from A's nearest recipe of the pair (count of recipes):")
    for k, v in field.most_common(): print(f"    {k:18s} {v}")
    print("  how many fields differ:", dict(sorted(nfields.items())))

if __name__ == '__main__' and len(sys.argv) == 4 and sys.argv[1] == 'diff':
    diff(sys.argv[2], sys.argv[3])
