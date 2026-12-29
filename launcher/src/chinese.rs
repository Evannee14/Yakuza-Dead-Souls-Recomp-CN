//! Chinese edition: the translation layer (translation-cn/) and the menus' text patch, built from the player's own
//! files: the US game as installed and 美希命's Chinese update PKG (built on the Japanese release).
//!
//! The package ships `chinese/cn_build.json` (repo tools/cn_recipe.py): for every file of the layer, how it is made
//! from the US and the CN file (the whole CN file, a US archive with some entries from the CN one, pieces of both
//! plus a few literal bytes, or a texture with our Chinese art), with the SHA-1 of every input and output; our
//! labels as PNG; the menus' Chinese text by guest address. Nothing in it is game data: the English bytes the text
//! patch carries are read here from the package's EBOOT, and everything else comes from the player's files.
//!
//! The art follows tools/cn_art.py operation for operation (same arithmetic), so the result is checked against the
//! recipe's SHA-1 like every other file.

use crate::install::Shared;
use serde_json::Value;
use std::collections::HashMap;
use std::fs;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

pub const RECIPE: &str = "cn_build.json";
pub const FORMAT: &str = "dscn-build 1";
/// written last into translation-cn/: the layer is complete
pub const DONE: &str = "build.ok";
pub const TEXT_PATCH: &str = "text_patch.txt";
/// (2026-12-26) the save list's character map (repo tools/cn_text/savedlg_map.py; engine vk_overlay_saves.cpp,
/// PS3_SAVEDLG_CHARMAP): the game writes a save's description as plain Shift-JIS, so characters drawn in borrowed
/// font cells would read as the cells' Japanese characters in the list
const SAVEDLG_MAP: &str = include_str!("../../translation/cn/font/savedlg_map.tsv");

/// The character map in work/, written when missing or changed. None if it cannot be written.
pub fn savedlg_map(work: &Path) -> Option<PathBuf> {
    let p = work.join("savedlg_map.tsv");
    if fs::read(&p).map(|b| b != SAVEDLG_MAP.as_bytes()).unwrap_or(true) {
        let tmp = work.join("savedlg_map.tsv.new");
        fs::create_dir_all(work).ok()?;
        fs::write(&tmp, SAVEDLG_MAP).ok()?;
        fs::rename(&tmp, &p).ok()?;
    }
    Some(p)
}

fn err<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

fn sha1(b: &[u8]) -> String {
    sha1_smol::Sha1::from(b).digest().to_string()
}

// ---- PKG (debug/non-finalized packages: a SHA-1 keystream) --------------------------------------------

pub struct Pkg {
    f: fs::File,
    data_off: u64,
    qa: [u8; 16],
    /// lower-case entry name -> (offset in the data area, size)
    pub files: HashMap<String, (u64, u64)>,
}

impl Pkg {
    pub fn open(path: &Path) -> Result<Pkg, String> {
        let mut f = fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut h = [0u8; 0xA0];
        f.read_exact(&mut h).map_err(|_| "not a PS3 PKG (too short)".to_string())?;
        if &h[..4] != b"\x7fPKG" {
            return Err("not a PS3 PKG".into());
        }
        let be32 = |o: usize| u32::from_be_bytes(h[o..o + 4].try_into().unwrap());
        let be64 = |o: usize| u64::from_be_bytes(h[o..o + 8].try_into().unwrap());
        let items = be32(0x14) as u64;
        let data_off = be64(0x20);
        let data_size = be64(0x28);
        let mut qa = [0u8; 16];
        qa.copy_from_slice(&h[0x60..0x70]);
        let mut p = Pkg { f, data_off, qa, files: HashMap::new() };
        let tlen = (items * 0x20 + (1 << 20)).min(data_size);
        let t = p.read(0, tlen)?;
        for i in 0..items as usize {
            let e = t.get(i * 0x20..i * 0x20 + 0x20).ok_or("PKG table cut short")?;
            let no = u32::from_be_bytes(e[0..4].try_into().unwrap()) as usize;
            let ns = u32::from_be_bytes(e[4..8].try_into().unwrap()) as usize;
            let fo = u64::from_be_bytes(e[8..16].try_into().unwrap());
            let fs_ = u64::from_be_bytes(e[16..24].try_into().unwrap());
            let name = t.get(no..no + ns).ok_or("PKG name outside its table")?;
            if name.is_empty() || name.iter().any(|&c| !(0x20..0x7F).contains(&c)) {
                return Err("this PKG is not the Chinese patch (its file table does not decrypt)".into());
            }
            p.files.insert(String::from_utf8_lossy(name).to_lowercase(), (fo, fs_));
        }
        Ok(p)
    }

    /// `len` bytes at `off` of the data area, decrypted
    pub fn read(&mut self, off: u64, len: u64) -> Result<Vec<u8>, String> {
        let sb = off / 16;
        let skip = (off - sb * 16) as usize;
        let n = ((skip as u64 + len + 15) / 16) as usize;
        self.f.seek(SeekFrom::Start(self.data_off + sb * 16)).map_err(err)?;
        let mut buf = vec![0u8; n * 16];
        let mut got = 0;
        while got < buf.len() {
            match self.f.read(&mut buf[got..]).map_err(err)? {
                0 => break,
                k => got += k,
            }
        }
        buf.truncate(got);
        let mut k = [0u8; 0x40];
        k[0..8].copy_from_slice(&self.qa[0..8]);
        k[8..16].copy_from_slice(&self.qa[0..8]);
        k[16..24].copy_from_slice(&self.qa[8..16]);
        k[24..32].copy_from_slice(&self.qa[8..16]);
        for (i, blk) in buf.chunks_mut(16).enumerate() {
            k[0x38..0x40].copy_from_slice(&(sb + i as u64).to_be_bytes());
            let d = sha1_smol::Sha1::from(&k[..]).digest().bytes();
            for (x, y) in blk.iter_mut().zip(d.iter()) {
                *x ^= y;
            }
        }
        let end = (skip + len as usize).min(buf.len());
        buf.truncate(end);
        buf.drain(..skip.min(end));
        Ok(buf)
    }

    /// a file under USRDIR (`rel` as in the recipe), or None
    pub fn usrdir_file(&mut self, rel: &str) -> Result<Option<Vec<u8>>, String> {
        match self.files.get(&format!("usrdir/{}", rel.to_lowercase())).copied() {
            Some((o, n)) => self.read(o, n).map(Some),
            None => Ok(None),
        }
    }
}

// ---- SLLZ and PARC (as tools/cn_merge.py) --------------------------------------------------------------

pub fn sllz_decompress(d: &[u8]) -> Result<Vec<u8>, String> {
    if d.len() < 16 || &d[..4] != b"SLLZ" {
        return Err("not SLLZ".into());
    }
    let le = d[4] == 0;
    if d[5] != 1 {
        return Err(format!("SLLZ version {} not supported", d[5]));
    }
    let hsize = if le { u16::from_le_bytes([d[6], d[7]]) } else { u16::from_be_bytes([d[6], d[7]]) } as usize;
    let dsize = if le { u32::from_le_bytes(d[8..12].try_into().unwrap()) } else { u32::from_be_bytes(d[8..12].try_into().unwrap()) } as usize;
    let at = |i: usize| -> u8 { d.get(i).copied().unwrap_or(0) };
    let mut out: Vec<u8> = Vec::with_capacity(dsize);
    let mut i = hsize;
    let mut flag = at(i);
    i += 1;
    let mut left = 8;
    while out.len() < dsize {
        let bit = flag & 0x80;
        flag <<= 1;
        left -= 1;
        if left == 0 {
            flag = at(i);
            i += 1;
            left = 8;
        }
        if bit != 0 {
            let v = at(i) as usize | (at(i + 1) as usize) << 8;
            i += 2;
            let dist = 1 + (v >> 4);
            if dist > out.len() {
                return Err("SLLZ reference before the start".into());
            }
            let s = out.len() - dist;
            for k in 0..3 + (v & 0xF) {
                let b = out[s + k];
                out.push(b);
            }
        } else {
            if i >= d.len() {
                return Err("SLLZ data cut short".into());
            }
            out.push(d[i]);
            i += 1;
        }
    }
    out.truncate(dsize);
    Ok(out)
}

const ALIGN: u64 = 0x800;

fn align(x: u64) -> u64 {
    (x + ALIGN - 1) / ALIGN * ALIGN
}

pub struct Par<'a> {
    head: Vec<u8>,
    nfo: u32,
    ofo: u32,
    nfi: u32,
    ofi: u32,
    tables: Vec<u8>,
    names: Vec<String>,
    folders: Vec<[u32; 4]>,
    /// [flags, size, stored, offset]
    entries: Vec<[u64; 4]>,
    bodies: Vec<std::borrow::Cow<'a, [u8]>>,
}

impl<'a> Par<'a> {
    pub fn parse(d: &'a [u8]) -> Result<Par<'a>, String> {
        if d.len() < 0x20 || &d[..4] != b"PARC" {
            return Err("not PARC".into());
        }
        let be = |o: usize| -> Result<u32, String> {
            d.get(o..o + 4).map(|b| u32::from_be_bytes(b.try_into().unwrap())).ok_or_else(|| "PARC cut short".to_string())
        };
        let (nfo, ofo, nfi, ofi) = (be(0x10)?, be(0x14)?, be(0x18)?, be(0x1C)?);
        let tend = ofi as usize + 32 * nfi as usize;
        let tables = d.get(0x20..tend).ok_or("PARC tables cut short")?.to_vec();
        let mut names = vec![];
        for k in 0..(nfo + nfi) as usize {
            let r = d.get(0x20 + 64 * k..0x20 + 64 * (k + 1)).ok_or("PARC names cut short")?;
            let n = r.split(|&c| c == 0).next().unwrap_or(&[]);
            names.push(n.iter().map(|&c| c as char).collect::<String>());
        }
        let mut folders = vec![];
        for k in 0..nfo as usize {
            let o = ofo as usize + 32 * k;
            folders.push([be(o)?, be(o + 4)?, be(o + 8)?, be(o + 12)?]);
        }
        let mut entries = vec![];
        let mut bodies = vec![];
        for k in 0..nfi as usize {
            let o = ofi as usize + 32 * k;
            let (flags, size, stored, off, offhi) = (be(o)?, be(o + 4)?, be(o + 8)?, be(o + 12)?, be(o + 20)?);
            let off = off as u64 | (offhi as u64) << 32;
            let n = if flags & 0x8000_0000 != 0 { stored } else { size } as u64;
            let b = d.get(off as usize..(off + n) as usize).ok_or("PARC entry outside the file")?;
            entries.push([flags as u64, size as u64, stored as u64, off]);
            bodies.push(std::borrow::Cow::Borrowed(b));
        }
        Ok(Par { head: d[..0x10].to_vec(), nfo, ofo, nfi, ofi, tables, names, folders, entries, bodies })
    }

    /// lower-case path inside the archive -> file index
    pub fn paths(&self) -> HashMap<String, usize> {
        let mut out = HashMap::new();
        fn walk(p: &Par, fi: usize, prefix: &str, out: &mut HashMap<String, usize>) {
            let [nsub, fsub, nfile, ffile] = p.folders[fi];
            for j in ffile..ffile + nfile {
                let n = &p.names[p.nfo as usize + j as usize];
                out.insert(format!("{prefix}{n}").to_lowercase(), j as usize);
            }
            for s in fsub..fsub + nsub {
                walk(p, s as usize, &format!("{prefix}{}/", p.names[s as usize]), out);
            }
        }
        if self.nfo > 0 {
            walk(self, 0, "", &mut out);
        }
        out
    }

    pub fn plain(&self, j: usize) -> Result<Vec<u8>, String> {
        if self.entries[j][0] & 0x8000_0000 != 0 {
            sllz_decompress(&self.bodies[j])
        } else {
            Ok(self.bodies[j].to_vec())
        }
    }

    fn set_body(&mut self, j: usize, stored: std::borrow::Cow<'a, [u8]>, flags: u64, size: u64) {
        self.entries[j][0] = flags;
        self.entries[j][1] = size;
        self.entries[j][2] = stored.len() as u64;
        self.bodies[j] = stored;
    }

    /// the archive laid out again (cn_merge.py Par.write), into `w`
    pub fn write_to<W: Write>(&self, w: &mut W) -> Result<(), String> {
        let end = 0x20 + self.tables.len() as u64;
        let mut pos = align(end);
        let mut order: Vec<usize> = (0..self.nfi as usize).collect();
        order.sort_by_key(|&j| self.entries[j][3]);
        let mut offs = vec![0u64; self.nfi as usize];
        for &j in &order {
            let n = self.bodies[j].len() as u64;
            if self.entries[j][3] % ALIGN == 0 || (n > 0 && pos % ALIGN + n > ALIGN) {
                pos = align(pos);
            }
            offs[j] = pos;
            pos += n;
        }
        let total = align(pos);
        let mut head = vec![0u8; end as usize];
        head[..0x10].copy_from_slice(&self.head);
        for (k, v) in [self.nfo, self.ofo, self.nfi, self.ofi].iter().enumerate() {
            head[0x10 + 4 * k..0x14 + 4 * k].copy_from_slice(&v.to_be_bytes());
        }
        head[0x20..].copy_from_slice(&self.tables);
        for j in 0..self.nfi as usize {
            let e = self.ofi as usize + 32 * j;
            let [flags, mut size, mut stored, _] = self.entries[j];
            if flags & 0x8000_0000 == 0 {
                size = self.bodies[j].len() as u64;
                stored = size;
            }
            let o = offs[j];
            for (k, v) in [flags, size, stored, o & 0xFFFF_FFFF].iter().enumerate() {
                head[e + 4 * k..e + 4 * k + 4].copy_from_slice(&(*v as u32).to_be_bytes());
            }
            head[e + 20..e + 24].copy_from_slice(&((o >> 32) as u32).to_be_bytes());
        }
        w.write_all(&head).map_err(err)?;
        let mut at = end;
        let zeros = vec![0u8; ALIGN as usize];
        let mut pad = |w: &mut W, at: &mut u64, to: u64| -> Result<(), String> {
            while *at < to {
                let k = (to - *at).min(ALIGN) as usize;
                w.write_all(&zeros[..k]).map_err(err)?;
                *at += k as u64;
            }
            Ok(())
        };
        for &j in &order {
            pad(w, &mut at, offs[j])?;
            w.write_all(&self.bodies[j]).map_err(err)?;
            at += self.bodies[j].len() as u64;
        }
        pad(w, &mut at, total)?;
        Ok(())
    }

    pub fn write(&self) -> Result<Vec<u8>, String> {
        let mut v = vec![];
        self.write_to(&mut v)?;
        Ok(v)
    }
}

// ---- DDS / DXT and the art operations (as tools/cn_art.py) ------------------------------------------------

type Px = [i64; 4];

struct Dds {
    w: i64,
    h: i64,
    fmt: u8, // 1, 3 or 5 (DXT1/3/5)
    data: Vec<u8>,
    bw: i64,
    bs: usize,
    cache: HashMap<(i64, i64), [Px; 16]>,
    dirty: std::collections::BTreeSet<(i64, i64)>,
}

fn rgb565(c: u16) -> [i64; 3] {
    let c = c as i64;
    [((c >> 11) & 31) * 255 / 31, ((c >> 5) & 63) * 255 / 63, (c & 31) * 255 / 31]
}

fn decode(fmt: u8, b: &[u8]) -> [Px; 16] {
    if fmt == 1 {
        // opaque four-colour blocks; a three-colour block (c0 <= c1) has black-transparent index 3
        let c0 = u16::from_le_bytes([b[0], b[1]]);
        let c1 = u16::from_le_bytes([b[2], b[3]]);
        let (p0, p1) = (rgb565(c0), rgb565(c1));
        let pal: [Px; 4] = if c0 > c1 {
            [[p0[0], p0[1], p0[2], 255], [p1[0], p1[1], p1[2], 255],
             { let m = [0, 1, 2].map(|k| (2 * p0[k] + p1[k]) / 3); [m[0], m[1], m[2], 255] },
             { let m = [0, 1, 2].map(|k| (p0[k] + 2 * p1[k]) / 3); [m[0], m[1], m[2], 255] }]
        } else {
            [[p0[0], p0[1], p0[2], 255], [p1[0], p1[1], p1[2], 255],
             { let m = [0, 1, 2].map(|k| (p0[k] + p1[k]) / 2); [m[0], m[1], m[2], 255] }, [0, 0, 0, 0]]
        };
        let idx = u32::from_le_bytes(b[4..8].try_into().unwrap());
        let mut out = [[0i64; 4]; 16];
        for (i, o) in out.iter_mut().enumerate() {
            *o = pal[((idx >> (2 * i)) & 3) as usize];
        }
        return out;
    }
    let dxt5 = fmt == 5;
    let mut alpha = [0i64; 16];
    if !dxt5 {
        let a = u64::from_le_bytes(b[..8].try_into().unwrap());
        for (i, v) in alpha.iter_mut().enumerate() {
            *v = ((a >> (4 * i)) & 15) as i64 * 17;
        }
    } else {
        let (a0, a1) = (b[0] as i64, b[1] as i64);
        let mut pal = vec![a0, a1];
        if a0 > a1 {
            pal.extend((1..7).map(|i| ((7 - i) * a0 + i * a1) / 7));
        } else {
            pal.extend((1..5).map(|i| ((5 - i) * a0 + i * a1) / 5));
            pal.extend([0, 255]);
        }
        let mut bits = 0u64;
        for (k, &x) in b[2..8].iter().enumerate() {
            bits |= (x as u64) << (8 * k);
        }
        for (i, v) in alpha.iter_mut().enumerate() {
            *v = pal[((bits >> (3 * i)) & 7) as usize];
        }
    }
    let c0 = u16::from_le_bytes([b[8], b[9]]);
    let c1 = u16::from_le_bytes([b[10], b[11]]);
    let (p0, p1) = (rgb565(c0), rgb565(c1));
    let pal = [p0, p1, [0, 1, 2].map(|k| (2 * p0[k] + p1[k]) / 3), [0, 1, 2].map(|k| (p0[k] + 2 * p1[k]) / 3)];
    let idx = u32::from_le_bytes(b[12..16].try_into().unwrap());
    let mut out = [[0i64; 4]; 16];
    for i in 0..16 {
        let c = pal[((idx >> (2 * i)) & 3) as usize];
        out[i] = [c[0], c[1], c[2], alpha[i]];
    }
    out
}

fn to565(p: &Px) -> u16 {
    (((p[0] * 31 + 127) / 255) << 11 | ((p[1] * 63 + 127) / 255) << 5 | ((p[2] * 31 + 127) / 255)) as u16
}

/// index of the first smallest key (Python's min(range, key=...))
fn argmin(n: usize, key: impl Fn(usize) -> i64) -> usize {
    let mut best = 0;
    for k in 1..n {
        if key(k) < key(best) {
            best = k;
        }
    }
    best
}

/// a block's bytes (the first 8 for DXT1, which has no alpha part: its four-colour mode, c0 > c1, is opaque)
fn encode(fmt: u8, px: &[Px; 16]) -> [u8; 16] {
    let e = encode35(fmt == 5, px);
    if fmt != 1 {
        return e;
    }
    let mut out = [0u8; 16];
    out[..8].copy_from_slice(&e[8..]);
    out
}

fn encode35(dxt5: bool, px: &[Px; 16]) -> [u8; 16] {
    let mut out = [0u8; 16];
    if !dxt5 {
        let mut a = 0u64;
        for (i, p) in px.iter().enumerate() {
            a |= (((p[3] + 8) / 17) as u64) << (4 * i);
        }
        out[..8].copy_from_slice(&a.to_le_bytes());
    } else {
        let vals: Vec<i64> = px.iter().map(|p| p[3]).collect();
        let (hi, lo) = (*vals.iter().max().unwrap(), *vals.iter().min().unwrap());
        out[0] = hi as u8;
        out[1] = lo as u8;
        if hi != lo {
            let mut pal = vec![hi, lo];
            pal.extend((1..7).map(|i| ((7 - i) * hi + i * lo) / 7));
            let mut bits = 0u64;
            for (i, &v) in vals.iter().enumerate() {
                bits |= (argmin(8, |k| (pal[k] - v).abs()) as u64) << (3 * i);
            }
            out[2..8].copy_from_slice(&bits.to_le_bytes()[..6]);
        }
    }
    let vis: Vec<&Px> = { let v: Vec<&Px> = px.iter().filter(|p| p[3] > 0).collect(); if v.is_empty() { px.iter().collect() } else { v } };
    let lum = |p: &Px| 2 * p[0] + 5 * p[1] + p[2];
    let mut e0 = vis[0];
    let mut e1 = vis[0];
    for p in &vis[1..] {
        if lum(p) > lum(e0) {
            e0 = p;
        }
        if lum(p) < lum(e1) {
            e1 = p;
        }
    }
    let (mut c0, mut c1) = (to565(e0), to565(e1));
    if c0 < c1 {
        std::mem::swap(&mut c0, &mut c1);
    } else if c0 == c1 {
        out[8..10].copy_from_slice(&c0.to_le_bytes());
        out[10..12].copy_from_slice(&c1.to_le_bytes());
        return out;
    }
    let (p0, p1) = (rgb565(c0), rgb565(c1));
    let pal = [p0, p1, [0, 1, 2].map(|k| (2 * p0[k] + p1[k]) / 3), [0, 1, 2].map(|k| (p0[k] + 2 * p1[k]) / 3)];
    let mut idx = 0u32;
    for (i, p) in px.iter().enumerate() {
        let k = argmin(4, |j| (0..3).map(|t| (pal[j][t] - p[t]).pow(2)).sum());
        idx |= (k as u32) << (2 * i);
    }
    out[8..10].copy_from_slice(&c0.to_le_bytes());
    out[10..12].copy_from_slice(&c1.to_le_bytes());
    out[12..16].copy_from_slice(&idx.to_le_bytes());
    out
}

impl Dds {
    fn new(data: &[u8]) -> Result<Dds, String> {
        if data.len() < 128 || &data[..4] != b"DDS " || u32::from_le_bytes(data[4..8].try_into().unwrap()) != 124 {
            return Err("not a DDS file".into());
        }
        let h = u32::from_le_bytes(data[12..16].try_into().unwrap()) as i64;
        let w = u32::from_le_bytes(data[16..20].try_into().unwrap()) as i64;
        let fmt = match &data[84..88] {
            b"DXT1" => 1,
            b"DXT3" => 3,
            b"DXT5" => 5,
            f => return Err(format!("unsupported DDS format {:?}", String::from_utf8_lossy(f))),
        };
        let bs = if fmt == 1 { 8 } else { 16 };
        Ok(Dds { w, h, fmt, data: data.to_vec(), bw: (w + 3) / 4, bs, cache: HashMap::new(), dirty: Default::default() })
    }
    fn off(&self, bx: i64, by: i64) -> usize {
        128 + (by * self.bw + bx) as usize * self.bs
    }
    fn block(&mut self, bx: i64, by: i64) -> &mut [Px; 16] {
        let o = self.off(bx, by);
        let (fmt, bs, data) = (self.fmt, self.bs, &self.data);
        self.cache.entry((bx, by)).or_insert_with(|| decode(fmt, &data[o..o + bs]))
    }
    fn get(&mut self, x: i64, y: i64) -> Px {
        self.block(x >> 2, y >> 2)[((y & 3) * 4 + (x & 3)) as usize]
    }
    fn put(&mut self, x: i64, y: i64, p: Px) {
        self.block(x >> 2, y >> 2)[((y & 3) * 4 + (x & 3)) as usize] = p;
        self.dirty.insert((x >> 2, y >> 2));
    }
    fn flush(&mut self) {
        for (bx, by) in std::mem::take(&mut self.dirty) {
            let o = self.off(bx, by);
            let e = encode(self.fmt, &self.cache[&(bx, by)]);
            let bs = self.bs;
            self.data[o..o + bs].copy_from_slice(&e[..bs]);
        }
    }
}

fn sample(src: &mut Dds, r: [i64; 4], sw: i64, sh: i64) -> Vec<Vec<Px>> {
    let [x0, y0, x1, y1] = r;
    let (w, h) = (x1 - x0, y1 - y0);
    let mut out = vec![];
    for j in 0..sh {
        let fy0 = y0 as f64 + (j * h) as f64 / sh as f64;
        let fy1 = y0 as f64 + ((j + 1) * h) as f64 / sh as f64;
        let mut row = vec![];
        for i in 0..sw {
            let fx0 = x0 as f64 + (i * w) as f64 / sw as f64;
            let fx1 = x0 as f64 + ((i + 1) * w) as f64 / sw as f64;
            let mut acc = [0f64; 4];
            let mut tot = 0f64;
            for y in fy0.floor() as i64..fy1.ceil() as i64 {
                let wy = fy1.min((y + 1) as f64) - fy0.max(y as f64);
                for x in fx0.floor() as i64..fx1.ceil() as i64 {
                    let wx = fx1.min((x + 1) as f64) - fx0.max(x as f64);
                    let p = src.get(x, y);
                    let k = wx * wy;
                    acc[0] += (p[0] * p[3]) as f64 * k;
                    acc[1] += (p[1] * p[3]) as f64 * k;
                    acc[2] += (p[2] * p[3]) as f64 * k;
                    acc[3] += p[3] as f64 * k;
                    tot += k;
                }
            }
            let c = |c: usize| if acc[3] != 0.0 { (acc[c] / acc[3] + 0.5) as i64 } else { 0 };
            row.push([c(0), c(1), c(2), (acc[3] / tot + 0.5) as i64]);
        }
        out.push(row);
    }
    out
}

fn clear(us: &mut Dds, r: [i64; 4]) {
    for y in r[1]..r[3] {
        for x in r[0]..r[2] {
            us.put(x, y, [0, 0, 0, 0]);
        }
    }
}

fn piece(us: &mut Dds, cn: &mut Dds, s: [i64; 4], d: [i64; 4], how: &str) {
    let (sw, sh) = (s[2] - s[0], s[3] - s[1]);
    let (dw, dh) = (d[2] - d[0], d[3] - d[1]);
    clear(us, d);
    let (w, h) = if how == "copy" {
        (sw, sh)
    } else {
        let mut k = (dw as f64 / sw as f64).min(dh as f64 / sh as f64);
        if how != "fit" {
            k = k.min(1.0);
        }
        (((sw as f64 * k).round_ties_even() as i64).max(1), ((sh as f64 * k).round_ties_even() as i64).max(1))
    };
    let px = sample(cn, s, w, h);
    let x = d[0] + if how == "left" || how == "copy" { 0 } else { (dw - w).div_euclid(2) };
    let y = d[1] + if how == "copy" { 0 } else { (dh - h).div_euclid(2) };
    for j in 0..h {
        for i in 0..w {
            if 0 <= x + i && x + i < us.w && 0 <= y + j && y + j < us.h {
                us.put(x + i, y + j, px[j as usize][i as usize]);
            }
        }
    }
}

fn glow(us: &mut Dds, s: [i64; 4], d: [i64; 4]) {
    let (w, h) = ((d[2] - d[0]) as usize, (d[3] - d[1]) as usize);
    let px = sample(us, s, w as i64, h as i64);
    let mut a: Vec<Vec<f64>> = px.iter().map(|r| r.iter().map(|p| p[3] as f64).collect()).collect();
    for _ in 0..2 {
        let mut b = vec![vec![0f64; w]; h];
        for y in 0..h {
            for x in 0..w {
                let (ya, yb, xa, xb) = (y.saturating_sub(1), (y + 2).min(h), x.saturating_sub(1), (x + 2).min(w));
                let mut s = 0f64;
                for yy in ya..yb {
                    for xx in xa..xb {
                        s += a[yy][xx];
                    }
                }
                b[y][x] = s / ((yb - ya) * (xb - xa)) as f64;
            }
        }
        a = b;
    }
    clear(us, d);
    for y in 0..h {
        for x in 0..w {
            us.put(d[0] + x as i64, d[1] + y as i64, [255, 255, 255, ((a[y][x] * 1.6 + 0.5) as i64).min(255)]);
        }
    }
}

/// 8-bit RGB/RGBA PNG, non-interlaced -> (w, h, rows)
fn read_png(d: &[u8]) -> Result<(i64, i64, Vec<Vec<Px>>), String> {
    if d.len() < 8 || &d[..8] != b"\x89PNG\r\n\x1a\n" {
        return Err("not a PNG".into());
    }
    let (mut o, mut idat, mut w, mut h, mut bpp) = (8usize, vec![], 0usize, 0usize, 4usize);
    while o + 8 <= d.len() {
        let n = u32::from_be_bytes(d[o..o + 4].try_into().unwrap()) as usize;
        let t = &d[o + 4..o + 8];
        let c = d.get(o + 8..o + 8 + n).ok_or("PNG cut short")?;
        if t == b"IHDR" {
            w = u32::from_be_bytes(c[0..4].try_into().unwrap()) as usize;
            h = u32::from_be_bytes(c[4..8].try_into().unwrap()) as usize;
            if c[8] != 8 || !(c[9] == 2 || c[9] == 6) || c[12] != 0 {
                return Err("only 8-bit RGB/RGBA, non-interlaced PNG".into());
            }
            bpp = if c[9] == 6 { 4 } else { 3 };
        } else if t == b"IDAT" {
            idat.extend_from_slice(c);
        }
        o += 12 + n;
    }
    let mut raw = vec![];
    flate2::read::ZlibDecoder::new(&idat[..]).read_to_end(&mut raw).map_err(err)?;
    let stride = w * bpp;
    let mut prev = vec![0u8; stride];
    let mut rows = vec![];
    let mut p = 0;
    for _ in 0..h {
        let f = raw[p];
        let mut line = raw[p + 1..p + 1 + stride].to_vec();
        p += 1 + stride;
        for i in 0..stride {
            let a = if i >= bpp { line[i - bpp] as i32 } else { 0 };
            let b = prev[i] as i32;
            let c = if i >= bpp { prev[i - bpp] as i32 } else { 0 };
            let add = match f {
                1 => a,
                2 => b,
                3 => (a + b) / 2,
                4 => {
                    let (pa, pb, pc) = ((b - c).abs(), (a - c).abs(), (a + b - 2 * c).abs());
                    if pa <= pb && pa <= pc { a } else if pb <= pc { b } else { c }
                }
                _ => 0,
            };
            line[i] = (line[i] as i32 + add) as u8;
        }
        rows.push(line.chunks(bpp).map(|q| [q[0] as i64, q[1] as i64, q[2] as i64, if bpp == 4 { q[3] as i64 } else { 255 }]).collect());
        prev = line;
    }
    Ok((w as i64, h as i64, rows))
}

fn image(us: &mut Dds, png: &[u8], d: [i64; 4], keep: bool) -> Result<(), String> {
    let (w, h, rows) = read_png(png)?;
    if !keep {
        clear(us, d);
    }
    let x0 = d[0] + (d[2] - d[0] - w).div_euclid(2);
    let y0 = d[1] + (d[3] - d[1] - h).div_euclid(2);
    for j in 0..h {
        for i in 0..w {
            let mut p = rows[j as usize][i as usize];
            let (x, y) = (x0 + i, y0 + j);
            if p[3] != 0 && 0 <= x && x < us.w && 0 <= y && y < us.h {
                if keep && p[3] < 255 {
                    let q = us.get(x, y);
                    let a = p[3] as f64 / 255.0;
                    let m = |c: usize| (p[c] as f64 * a + q[c] as f64 * (1.0 - a) + 0.5) as i64;
                    p = [m(0), m(1), m(2), p[3].max(q[3])];
                }
                us.put(x, y, p);
            }
        }
    }
    Ok(())
}

fn erase(us: &mut Dds, r: [i64; 4], light: bool, t: f64, g: i64, way: &str) {
    let [x0, y0, x1, y1] = r;
    let (w, h) = ((x1 - x0) as usize, (y1 - y0) as usize);
    let px: Vec<Vec<Px>> = (0..h).map(|j| (0..w).map(|i| us.get(x0 + i as i64, y0 + j as i64)).collect()).collect();
    let lum = |p: &Px| 0.3 * p[0] as f64 + 0.59 * p[1] as f64 + 0.11 * p[2] as f64;
    let m0: Vec<Vec<bool>> = px.iter().map(|row| row.iter().map(|p| (if light { lum(p) > t } else { lum(p) < t }) && p[3] > 32).collect()).collect();
    let g = g as usize;
    let m: Vec<Vec<bool>> = (0..h)
        .map(|j| (0..w).map(|i| {
            (j.saturating_sub(g)..(j + g + 1).min(h)).any(|jj| (i.saturating_sub(g)..(i + g + 1).min(w)).any(|ii| m0[jj][ii]))
        }).collect())
        .collect();
    fn fill(line: &[Px], mask: &[bool]) -> HashMap<usize, [f64; 4]> {
        let (mut out, n) = (HashMap::new(), line.len());
        let mut i = 0;
        while i < n {
            if !mask[i] {
                i += 1;
                continue;
            }
            let mut k = i;
            while k < n && mask[k] {
                k += 1;
            }
            let a = if i > 0 { Some(line[i - 1]) } else { None };
            let b = if k < n { Some(line[k]) } else { None };
            for q in i..k {
                match (a, b) {
                    (Some(a), Some(b)) => {
                        let f = (q - i + 1) as f64 / (k - i + 1) as f64;
                        out.insert(q, [0, 1, 2, 3].map(|c| a[c] as f64 + (b[c] - a[c]) as f64 * f));
                    }
                    (Some(v), None) | (None, Some(v)) => {
                        out.insert(q, v.map(|c| c as f64));
                    }
                    _ => {}
                }
            }
            i = k;
        }
        out
    }
    let hv: Vec<HashMap<usize, [f64; 4]>> = (0..h).map(|j| if way.contains('h') { fill(&px[j], &m[j]) } else { HashMap::new() }).collect();
    let vv: Vec<HashMap<usize, [f64; 4]>> = (0..w)
        .map(|i| {
            if way.contains('v') {
                let col: Vec<Px> = (0..h).map(|j| px[j][i]).collect();
                let mk: Vec<bool> = (0..h).map(|j| m[j][i]).collect();
                fill(&col, &mk)
            } else {
                HashMap::new()
            }
        })
        .collect();
    for j in 0..h {
        for i in 0..w {
            if m[j][i] {
                let c: Vec<[f64; 4]> = [hv[j].get(&i), vv[i].get(&j)].into_iter().flatten().copied().collect();
                if !c.is_empty() {
                    let v = [0, 1, 2, 3].map(|k| {
                        let mut s = 0f64;
                        for x in &c {
                            s += x[k];
                        }
                        (s / c.len() as f64 + 0.5) as i64
                    });
                    us.put(x0 + i as i64, y0 + j as i64, v);
                }
            }
        }
    }
}

/// cover rectangle d with the untouched picture's pixels (dx, dy) away, blended in over `feather` pixels at
/// the edges (erases a logo)
fn patch(us: &mut Dds, orig: &mut Dds, d: [i64; 4], dx: i64, dy: i64, feather: i64, order: Option<&str>) {
    for y in d[1]..d[3] {
        for x in d[0]..d[2] {
            let e = (x - d[0]).min(d[2] - 1 - x).min(y - d[1]).min(d[3] - 1 - y) + 1;
            let a = if e >= feather { 255 } else { e * 255 / feather };
            let p = channels(orig.get((x + dx).clamp(0, us.w - 1), (y + dy).clamp(0, us.h - 1)), order); // kept inside
            let q = us.get(x, y);
            us.put(x, y, [0, 1, 2, 3].map(|c| (p[c] * a + q[c] * (255 - a) + 127) / 255));
        }
    }
}

/// pixel p with its colour channels taken in `order` (e.g. "brg": red from blue, green from red, blue from green;
/// a pink copy of a blue button), alpha kept
fn channels(p: [i64; 4], order: Option<&str>) -> [i64; 4] {
    match order {
        Some(o) if o.len() == 3 => {
            let at = |k: usize| p["rgb".find(o.as_bytes()[k] as char).unwrap_or(k)];
            [at(0), at(1), at(2), p[3]]
        }
        _ => p,
    }
}

/// fill rectangle d with one column of the untouched picture, from (sx, sy) down: a button's plain middle
/// stretched over the word on it
fn column(us: &mut Dds, orig: &mut Dds, d: [i64; 4], sx: i64, sy: i64, order: Option<&str>) {
    for y in d[1]..d[3] {
        let p = channels(orig.get(sx, sy + y - d[1]), order);
        for x in d[0]..d[2] {
            us.put(x, y, p);
        }
    }
}

/// fill rectangle d with one row of the untouched picture, from (sx, sy) rightwards: a bar's flat middle without
/// the word on it
fn row(us: &mut Dds, orig: &mut Dds, d: [i64; 4], sx: i64, sy: i64, order: Option<&str>) {
    for x in d[0]..d[2] {
        let p = channels(orig.get(sx + x - d[0], sy), order);
        for y in d[1]..d[3] {
            us.put(x, y, p);
        }
    }
}

/// the patch's lettering in rectangle r moved by (dx, dy) onto what is there (r's first and last rows are clean:
/// their average is the patch's background). Without `shadow`: the patch's picture minus that background, added.
/// With `shadow` (%): each pixel is so much character as it is brighter than the background, drawn white over a
/// soft shadow (the characters one pixel down-right, blurred over 5 x 5, darkening by up to `shadow` %)
fn letters(us: &mut Dds, cn: &mut Dds, r: [i64; 4], dx: i64, dy: i64, shadow: Option<i64>) {
    let [x0, y0, x1, y1] = r;
    let mut cover: HashMap<(i64, i64), i64> = HashMap::new();
    for x in x0..x1 {
        let (t, b) = (cn.get(x, y0), cn.get(x, y1 - 1));
        let bg = [0, 1, 2].map(|c| (t[c] + b[c]) / 2);
        let den: i64 = (0..3).map(|c| 255 - bg[c]).sum();
        for y in y0..y1 {
            let (tx, ty) = (x + dx, y + dy);
            if tx < 0 || tx >= us.w || ty < 0 || ty >= us.h {
                continue;
            }
            let p = cn.get(x, y);
            if shadow.is_none() {
                let q = us.get(tx, ty);
                us.put(tx, ty, [(q[0] + p[0] - bg[0]).clamp(0, 255), (q[1] + p[1] - bg[1]).clamp(0, 255), (q[2] + p[2] - bg[2]).clamp(0, 255), q[3]]);
            } else {
                let num: i64 = (0..3).map(|c| p[c] - bg[c]).sum();
                cover.insert((tx, ty), if den > 0 { (num * 256).div_euclid(den).clamp(0, 256) } else { 0 });
            }
        }
    }
    let Some(shadow) = shadow else { return };
    for ty in (y0 + dy - 1)..(y1 + dy + 4) {
        for tx in (x0 + dx - 1)..(x1 + dx + 4) {
            if tx < 0 || tx >= us.w || ty < 0 || ty >= us.h {
                continue;
            }
            let mut sum = 0;
            for i in -2..3 {
                for j in -2..3 {
                    sum += cover.get(&(tx - 1 + i, ty - 1 + j)).copied().unwrap_or(0);
                }
            }
            let sm = sum / 25;
            let d = (2 * sm).min(256) * shadow / 100;
            let (a, q) = (cover.get(&(tx, ty)).copied().unwrap_or(0), us.get(tx, ty));
            let f = |c: usize| (255 * a + (q[c] * (256 - d) / 256) * (256 - a)) / 256;
            us.put(tx, ty, [f(0), f(1), f(2), q[3]]);
        }
    }
}

/// boolean grid m (h rows of w) grown by r in every direction (a square)
fn dilate(m: &[Vec<bool>], w: usize, h: usize, r: usize) -> Vec<Vec<bool>> {
    let mut out = vec![vec![false; w]; h];
    for y in 0..h {
        let mut ps = vec![0usize; w + 1];
        for x in 0..w {
            ps[x + 1] = ps[x] + m[y][x] as usize;
        }
        for x in 0..w {
            out[y][x] = ps[(x + r + 1).min(w)] > ps[x.saturating_sub(r)];
        }
    }
    let mut res = vec![vec![false; w]; h];
    for x in 0..w {
        let mut ps = vec![0usize; h + 1];
        for y in 0..h {
            ps[y + 1] = ps[y] + out[y][x] as usize;
        }
        for y in 0..h {
            res[y][x] = ps[(y + r + 1).min(h)] > ps[y.saturating_sub(r)];
        }
    }
    res
}

/// erase the lettering of the current picture (the patch's card, after `base cn`) in rectangle d using the
/// untouched US picture (the same photo under other lettering); see tools/cn_art.py unletter (same steps)
fn unletter(us: &mut Dds, orig: &mut Dds, d: [i64; 4], col: [i64; 3]) {
    let (w, h) = ((d[2] - d[0]) as usize, (d[3] - d[1]) as usize);
    let mut cur: Vec<Vec<Px>> = (0..h).map(|j| (0..w).map(|i| us.get(d[0] + i as i64, d[1] + j as i64)).collect()).collect();
    let rf: Vec<Vec<Px>> = (0..h).map(|j| (0..w).map(|i| orig.get(d[0] + i as i64, d[1] + j as i64)).collect()).collect();
    let letter = |p: &Px| {
        let (lo, hi) = (p[0].min(p[1]).min(p[2]), p[0].max(p[1]).max(p[2]));
        (lo >= 235 && hi - lo < 28) || (0..3).map(|k| (p[k] - col[k]).abs()).max().unwrap() < 55
    };
    let diff: Vec<Vec<bool>> = (0..h).map(|j| (0..w).map(|i| (0..3).map(|k| (cur[j][i][k] - rf[j][i][k]).abs()).max().unwrap() > 40).collect()).collect();
    let near = dilate(&diff, w, h, 4);
    let lc: Vec<Vec<bool>> = (0..h).map(|j| (0..w).map(|i| near[j][i] && letter(&cur[j][i])).collect()).collect();
    let lu: Vec<Vec<bool>> = (0..h).map(|j| (0..w).map(|i| near[j][i] && letter(&rf[j][i])).collect()).collect();
    let (ours, theirs) = (dilate(&lc, w, h, 2), dilate(&lu, w, h, 2));
    let mut known = vec![vec![true; w]; h];
    let mut holes = Vec::new();
    for j in 0..h {
        for i in 0..w {
            if ours[j][i] {
                if theirs[j][i] {
                    known[j][i] = false;
                    holes.push((i, j));
                } else {
                    cur[j][i] = rf[j][i];
                }
            }
        }
    }
    while !holes.is_empty() {
        let mut new = Vec::new();
        for &(i, j) in &holes {
            let (mut acc, mut n) = ([0i64; 4], 0i64);
            for jj in j.saturating_sub(2)..(j + 3).min(h) {
                for ii in i.saturating_sub(2)..(i + 3).min(w) {
                    if known[jj][ii] {
                        for k in 0..4 {
                            acc[k] += cur[jj][ii][k];
                        }
                        n += 1;
                    }
                }
            }
            if n > 0 {
                new.push((i, j, acc.map(|a| (a + n / 2) / n)));
            }
        }
        if new.is_empty() {
            break;
        }
        for (i, j, p) in new {
            cur[j][i] = p;
            known[j][i] = true;
        }
        holes.retain(|&(i, j)| !known[j][i]);
    }
    for j in 0..h {
        for i in 0..w {
            if ours[j][i] {
                us.put(d[0] + i as i64, d[1] + j as i64, cur[j][i]);
            }
        }
    }
}

/// src's rectangle s resampled to d and drawn in grey (brightest channel * tone / 255) into the green
/// channel, all the loading pictures use
fn mono(us: &mut Dds, src: &mut Dds, s: [i64; 4], d: [i64; 4], tone: i64, rgb: bool) {
    let (w, h) = (d[2] - d[0], d[3] - d[1]);
    let px = sample(src, s, w, h);
    for j in 0..h {
        for i in 0..w {
            let p = px[j as usize][i as usize];
            let (x, y) = (d[0] + i, d[1] + j);
            if p[3] != 0 && 0 <= x && x < us.w && 0 <= y && y < us.h {
                let v = p[0].max(p[1]).max(p[2]) * tone / 255;
                let mut q = us.get(x, y);
                for c in if rgb { 0..3 } else { 1..2 } {
                    q[c] = (q[c] * (255 - p[3]) + v * p[3] + 127) / 255;
                }
                if rgb {
                    q[3] = 255; // grey: all three channels, opaque (the boot screen's logo)
                }
                us.put(x, y, q);
            }
        }
    }
}

/// another file's bytes for an art `from` step: ("us" | "cn", path under USRDIR, which may go into archives)
type Load<'l> = dyn FnMut(&str, &str) -> Result<Vec<u8>, String> + 'l;

fn art(us_b: &[u8], cn_b: Option<&[u8]>, ops: &[Value], labels: &HashMap<String, Vec<u8>>, load: &mut Load) -> Result<Vec<u8>, String> {
    let mut us = Dds::new(us_b)?;
    let mut orig = Dds::new(us_b)?;
    let mut srcs: HashMap<String, Dds> = HashMap::new();
    let mut cn = match cn_b {
        Some(b) => Some(Dds::new(b)?),
        None => None,
    };
    let int = |v: &Value| v.as_i64().ok_or_else(|| "bad number in an art step".to_string());
    let rect = |o: &[Value], at: usize| -> Result<[i64; 4], String> { Ok([int(&o[at])?, int(&o[at + 1])?, int(&o[at + 2])?, int(&o[at + 3])?]) };
    for op in ops {
        let o = op.as_array().ok_or("bad art step")?;
        match o[0].as_str().unwrap_or("") {
            "clear" => clear(&mut us, rect(o, 1)?),
            k @ ("image" | "over") => {
                let name = o[1].as_str().unwrap_or("");
                let png = labels.get(name).ok_or_else(|| format!("label {name} missing"))?;
                image(&mut us, png, rect(o, 2)?, k == "over")?;
            }
            "erase" => {
                let t = o[6].as_f64().ok_or("bad erase threshold")?;
                erase(&mut us, rect(o, 1)?, o[5].as_str() == Some("light"), t, int(&o[7])?, o[8].as_str().unwrap_or("hv"));
            }
            "glow" => glow(&mut us, rect(o, 1)?, rect(o, 5)?),
            "from" => {
                let (kind, path, name) = (o[1].as_str().unwrap_or(""), o[2].as_str().unwrap_or(""), o[3].as_str().unwrap_or(""));
                srcs.insert(name.to_string(), Dds::new(&load(kind, path)?).map_err(|e| format!("{path}: {e}"))?);
            }
            "patch" => patch(&mut us, &mut orig, rect(o, 1)?, int(&o[5])?, int(&o[6])?, int(&o[7])?, o.get(8).and_then(|v| v.as_str())),
            "base" => {
                // start from the patch's picture as it is (its photo stays bit for bit)
                let c = cn.as_ref().ok_or("`base cn` needs the CN texture")?;
                if c.data.len() != us.data.len() || c.fmt != us.fmt {
                    return Err("`base cn` needs a CN picture of the same size and format".into());
                }
                us = Dds::new(&c.data)?;
            }
            "unletter" => {
                let hex = o[5].as_str().filter(|h| h.len() == 6).ok_or("bad unletter colour")?;
                let col = [0, 2, 4].map(|k| i64::from_str_radix(&hex[k..k + 2], 16).unwrap_or(0));
                unletter(&mut us, &mut orig, rect(o, 1)?, col);
            }
            "column" => column(&mut us, &mut orig, rect(o, 1)?, int(&o[5])?, int(&o[6])?, o.get(7).and_then(|v| v.as_str())),
            "row" => row(&mut us, &mut orig, rect(o, 1)?, int(&o[5])?, int(&o[6])?, o.get(7).and_then(|v| v.as_str())),
            "letters" => {
                let c = cn.as_mut().ok_or("`letters` needs the CN texture")?;
                letters(&mut us, c, rect(o, 1)?, int(&o[5])?, int(&o[6])?, o.get(7).and_then(|v| v.as_i64()));
            }
            k @ ("mono" | "grey") => {
                let name = o[1].as_str().unwrap_or("");
                let src = srcs.get_mut(name).ok_or_else(|| format!("art source {name} not loaded"))?;
                mono(&mut us, src, rect(o, 2)?, rect(o, 6)?, int(&o[10])?, k == "grey");
            }
            "piece" => {
                let c = cn.as_mut().ok_or("an art piece needs the CN texture")?;
                piece(&mut us, c, rect(o, 1)?, rect(o, 5)?, o[9].as_str().unwrap_or("left"));
            }
            k => return Err(format!("unknown art step {k}")),
        }
    }
    us.flush();
    Ok(us.data)
}

// ---- the recipe -------------------------------------------------------------------------------------------

struct Ctx {
    labels: HashMap<String, Vec<u8>>,
}

fn hex(s: &str) -> Result<Vec<u8>, String> {
    if s.len() % 2 != 0 {
        return Err("odd hex".into());
    }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).map_err(err)).collect()
}

/// a "delta": copies from the US (0) and CN (1) bytes, and literal bytes
fn undelta(ops: &Value, srcs: [&[u8]; 2]) -> Result<Vec<u8>, String> {
    let mut out = vec![];
    for op in ops.as_array().ok_or("bad delta")? {
        let o = op.as_array().ok_or("bad delta step")?;
        if o[0] == "l" {
            out.extend_from_slice(&hex(o[1].as_str().unwrap_or(""))?);
        } else {
            let (s, at, n) = (o[1].as_u64().unwrap_or(9) as usize, o[2].as_u64().unwrap_or(0) as usize, o[3].as_u64().unwrap_or(0) as usize);
            let src = srcs.get(s).ok_or("bad delta source")?;
            out.extend_from_slice(src.get(at..at + n).ok_or("delta step outside its source")?);
        }
    }
    Ok(out)
}

/// apply a "par" node's entries to US archive `u` (CN archive `c` as the source)
fn build_par<'a>(ctx: &Ctx, node: &serde_json::Map<String, Value>, u: &mut Par<'a>, c: Option<&Par<'a>>) -> Result<(), String> {
    let pu = u.paths();
    let pc = c.map(|c| c.paths()).unwrap_or_default();
    for (path, n) in node {
        let ju = *pu.get(path).ok_or_else(|| format!("{path}: not in the US archive"))?;
        let jc = pc.get(path).copied();
        match n["t"].as_str().unwrap_or("") {
            "cn" => {
                let (c, jc) = (c.ok_or("no CN archive")?, jc.ok_or_else(|| format!("{path}: not in the CN archive"))?);
                let [fl, size, _, _] = c.entries[jc];
                u.set_body(ju, c.bodies[jc].clone(), fl, size);
            }
            "par" => {
                let ub = u.plain(ju)?;
                let cb = match (c, jc) {
                    (Some(c), Some(jc)) => Some(c.plain(jc)?),
                    _ => None,
                };
                let mut nu = Par::parse(&ub)?;
                let nc = match &cb {
                    Some(b) if b.starts_with(b"PARC") => Some(Par::parse(b)?),
                    _ => None,
                };
                build_par(ctx, n["e"].as_object().ok_or("bad par node")?, &mut nu, nc.as_ref())?;
                let data = nu.write()?;
                drop(nu);
                u.set_body(ju, std::borrow::Cow::Owned(data), 0, 0);
            }
            "delta" => {
                // cutscene subtitles: the US auth.bin with the CN text
                let ub = u.plain(ju)?;
                let cb = match (c, jc) {
                    (Some(c), Some(jc)) => c.plain(jc)?,
                    _ => vec![],
                };
                let data = undelta(&n["ops"], [&ub, &cb]).map_err(|e| format!("{path}: {e}"))?;
                u.set_body(ju, std::borrow::Cow::Owned(data), 0, 0);
            }
            "art" => {
                let ub = u.plain(ju)?;
                let cb = match (c, jc) {
                    (Some(c), Some(jc)) => Some(c.plain(jc)?),
                    _ => None,
                };
                let mut no = |_: &str, p: &str| -> Result<Vec<u8>, String> { Err(format!("{p}: art sources inside archives are not supported")) };
                let data = art(&ub, cb.as_deref(), n["ops"].as_array().ok_or("bad art node")?, &ctx.labels, &mut no)
                    .map_err(|e| format!("{path}: {e}"))?;
                u.set_body(ju, std::borrow::Cow::Owned(data), 0, 0);
            }
            t => return Err(format!("{path}: unknown entry kind {t}")),
        }
    }
    Ok(())
}

/// a file of the installed US game ("us") or of the patch ("cn"), the path going into archives
/// (data/2d/cse.par/pjz_title.par/x.dds), as tools/cn_merge.py art_loader
fn load_src(usrdir: &Path, k: &mut Pkg, kind: &str, path: &str) -> Result<Vec<u8>, String> {
    let parts: Vec<&str> = path.split('/').collect();
    let mut found = None;
    for n in 1..=parts.len() {
        let rel = parts[..n].join("/");
        if n < parts.len() && !rel.to_lowercase().ends_with(".par") {
            continue; // a folder (the PKG lists folders as entries too)
        }
        let b = match kind {
            "us" => fs::read(usrdir.join(&rel)).ok(),
            "cn" => k.usrdir_file(&rel)?,
            _ => return Err(format!("unknown art source {kind}")),
        };
        if let Some(b) = b {
            found = Some((b, n));
            break;
        }
    }
    let (mut b, mut at) = found.ok_or_else(|| format!("{kind}: no {path}"))?;
    while at < parts.len() {
        let next = {
            let par = Par::parse(&b)?;
            let pp = par.paths();
            let mut n = 1;
            loop {
                if at + n > parts.len() {
                    return Err(format!("{kind}: no {path}"));
                }
                if let Some(&j) = pp.get(&parts[at..at + n].join("/")) {
                    break (par.plain(j)?, n);
                }
                n += 1;
            }
        };
        b = next.0;
        at += next.1;
    }
    Ok(b)
}

/// a writer that hashes what it writes
struct HashW<W: Write> {
    w: W,
    h: sha1_smol::Sha1,
}

impl<W: Write> Write for HashW<W> {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        let n = self.w.write(b)?;
        self.h.update(&b[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.w.flush()
    }
}

fn set_p(p: &Shared, step: &str, frac: f32) {
    if let Ok(mut g) = p.lock() {
        g.step = step.to_string();
        g.frac = frac;
        g.log.push(step.to_string());
    }
}

/// The package's recipe (engine/chinese/cn_build.json beside the modules).
pub fn recipe_path(lay: &crate::layout::Layout) -> PathBuf {
    if lay.app.is_some() { lay.modules.join("chinese").join(RECIPE) } else { lay.work.join("chinese").join(RECIPE) }
}

pub fn load_recipe(path: &Path) -> Result<Value, String> {
    let t = fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let v: Value = serde_json::from_str(&t).map_err(err)?;
    if v["format"].as_str() != Some(FORMAT) {
        return Err(format!("{}: not a {FORMAT} recipe", path.display()));
    }
    Ok(v)
}

/// Does `pkg` look like the patch the recipe was made for? (its PARAM.SFO and the first CN input it needs)
pub fn check_pkg(recipe: &Value, pkg: &Path) -> Result<(), String> {
    let mut k = Pkg::open(pkg)?;
    for f in recipe["files"].as_array().ok_or("bad recipe")? {
        if let Some(want) = f["cn"].as_str() {
            let rel = f["path"].as_str().unwrap_or("");
            let b = k.usrdir_file(rel)?.ok_or_else(|| format!("this PKG has no {rel}: it is not 美希命's Chinese patch"))?;
            if sha1(&b) != want {
                return Err(format!("{rel} in this PKG is not the one expected: this version needs 美希命's Chinese patch v2"));
            }
            return Ok(());
        }
    }
    Ok(())
}

/// The installed EBOOT.BIN is a SELF ("SCE\0"), as on a decrypted disc; an encrypted dump's is noise.
fn game_decrypted(usrdir: &Path) -> bool {
    let mut h = [0u8; 4];
    fs::File::open(usrdir.join("EBOOT.BIN")).and_then(|mut f| std::io::Read::read_exact(&mut f, &mut h)).is_ok() && &h == b"SCE\0"
}

/// Build translation-cn/ (`out`) from the installed US game (`usrdir`), the CN PKG and the package's EBOOT.
pub fn build(recipe: &Value, usrdir: &Path, pkg: &Path, eboot: &Path, out: &Path, p: &Shared) -> Result<String, String> {
    let mut k = Pkg::open(pkg)?;
    let mut labels = HashMap::new();
    for (n, h) in recipe["labels"].as_object().ok_or("bad recipe: labels")? {
        labels.insert(n.clone(), hex(h.as_str().unwrap_or(""))?);
    }
    let ctx = Ctx { labels };
    let tmp = out.with_extension("building");
    let _ = fs::remove_dir_all(&tmp);
    let files = recipe["files"].as_array().ok_or("bad recipe: files")?;
    let total = files.len();
    for (i, f) in files.iter().enumerate() {
        let rel = f["path"].as_str().ok_or("bad recipe: path")?;
        set_p(p, &format!("Building the Chinese files ({}/{total}): {rel}", i + 1), 0.05 + 0.85 * i as f32 / total as f32);
        let node = &f["node"];
        let ub = match f["us"].as_str() {
            Some(want) => {
                let path = usrdir.join(rel);
                let b = fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
                if sha1(&b) != want {
                    // a game copied by hand from an ISO that was never decrypted: the installer refuses such an
                    // ISO, but a hand copy skips it, and every data file is noise (a player's report, 2026-12-26)
                    if !game_decrypted(usrdir) {
                        return Err("the installed game's files are encrypted (copied from an ISO that was not decrypted): \
                                    decrypt the ISO, then install it from the Install tab".into());
                    }
                    return Err(format!("{rel} of the installed game is not the US disc's (BLUS30826 v1.00): verify the game files"));
                }
                Some(b)
            }
            None => None,
        };
        let cb = match f["cn"].as_str() {
            Some(want) => {
                let b = k.usrdir_file(rel)?.ok_or_else(|| format!("the PKG has no {rel}"))?;
                if sha1(&b) != want {
                    return Err(format!("{rel} in the PKG is not the one expected: this version needs 美希命's Chinese patch v2"));
                }
                Some(b)
            }
            None => None,
        };
        let dst = tmp.join("USRDIR").join(rel);
        fs::create_dir_all(dst.parent().unwrap()).map_err(err)?;
        let fh = fs::File::create(&dst).map_err(|e| format!("{}: {e}", dst.display()))?;
        let mut w = HashW { w: std::io::BufWriter::new(fh), h: sha1_smol::Sha1::new() };
        match node["t"].as_str().unwrap_or("") {
            "cn" => w.write_all(cb.as_deref().ok_or("no CN file")?).map_err(err)?,
            "delta" => {
                let srcs: [&[u8]; 2] = [ub.as_deref().unwrap_or(&[]), cb.as_deref().unwrap_or(&[])];
                w.write_all(&undelta(&node["ops"], srcs)?).map_err(err)?;
            }
            "art" => {
                let mut load = |kind: &str, path: &str| load_src(usrdir, &mut k, kind, path);
                let data = art(ub.as_deref().ok_or("no US file")?, cb.as_deref(), node["ops"].as_array().ok_or("bad art")?, &ctx.labels, &mut load)
                    .map_err(|e| format!("{rel}: {e}"))?;
                w.write_all(&data).map_err(err)?;
            }
            "par" => {
                let ubuf = ub.as_deref().ok_or("no US file")?;
                let mut u = Par::parse(ubuf).map_err(|e| format!("{rel}: {e}"))?;
                let c = match &cb {
                    Some(b) => Some(Par::parse(b).map_err(|e| format!("{rel} (CN): {e}"))?),
                    None => None,
                };
                build_par(&ctx, node["e"].as_object().ok_or("bad par")?, &mut u, c.as_ref()).map_err(|e| format!("{rel}: {e}"))?;
                u.write_to(&mut w)?;
            }
            t => return Err(format!("{rel}: unknown kind {t}")),
        }
        w.flush().map_err(err)?;
        if w.h.digest().to_string() != f["out"].as_str().unwrap_or("") {
            return Err(format!("{rel}: the built file is not the expected one (please report this)"));
        }
    }
    set_p(p, "Writing the Chinese menu text…", 0.92);
    let mut load = |kind: &str, path: &str| load_src(usrdir, &mut k, kind, path);
    let n = write_text_patch(recipe, eboot, &tmp.join(TEXT_PATCH), &ctx.labels, &mut load)?;
    fs::write(tmp.join(DONE), format!("{FORMAT}\n{total} files, {n} text entries\n")).map_err(err)?;
    if out.exists() {
        fs::remove_dir_all(out).map_err(|e| format!("{}: {e}", out.display()))?;
    }
    fs::rename(&tmp, out).map_err(|e| format!("{}: {e}", out.display()))?;
    Ok(format!("The Chinese edition is installed ({total} files, {n} menu texts)."))
}

/// The menus' text patch (engine runtime/prx/text_patch.h): our Chinese bytes by guest address, each with the
/// English bytes it replaces, read from the package's EBOOT (the engine writes an entry only over those bytes).
pub fn write_text_patch(recipe: &Value, eboot: &Path, out: &Path, labels: &HashMap<String, Vec<u8>>, load: &mut Load) -> Result<usize, String> {
    let b = fs::read(eboot).map_err(|e| format!("{}: {e}", eboot.display()))?;
    if b.len() < 0x40 || &b[..4] != b"\x7fELF" {
        return Err(format!("{}: not an ELF", eboot.display()));
    }
    let ph = u64::from_be_bytes(b[0x20..0x28].try_into().unwrap()) as usize;
    let n = u16::from_be_bytes([b[0x38], b[0x39]]) as usize;
    let mut segs = vec![];
    for i in 0..n {
        let o = ph + i * 56;
        let r = b.get(o..o + 56).ok_or("ELF program headers cut short")?;
        let t = u32::from_be_bytes(r[0..4].try_into().unwrap());
        let off = u64::from_be_bytes(r[8..16].try_into().unwrap());
        let va = u64::from_be_bytes(r[16..24].try_into().unwrap());
        let fs_ = u64::from_be_bytes(r[32..40].try_into().unwrap());
        if t == 1 {
            segs.push((off, va, fs_));
        }
    }
    let mut s = String::from("kenzan-text-patch 1\n# Yakuza: Dead Souls (BLUS30826) Chinese menus; font and terms: the Chinese patch by 美希命\n[EBOOT]\n");
    let text = recipe["text"].as_array().ok_or("bad recipe: text")?;
    for e in text {
        let (va, new) = (e[0].as_str().unwrap_or(""), hex(e[1].as_str().unwrap_or(""))?);
        let v = u64::from_str_radix(va, 16).map_err(err)?;
        let (off, sv, _) = segs.iter().find(|(_, sv, fs_)| *sv <= v && v < sv + fs_).ok_or_else(|| format!("{va}: not in the EBOOT"))?;
        let o = (off + v - sv) as usize;
        let orig = b.get(o..o + new.len()).ok_or_else(|| format!("{va}: outside the EBOOT"))?;
        // a string entry replaces a NUL-ended English string (a 4-byte entry repoints a UI table: keywords.tsv)
        if new.len() != 4 && orig.last() != Some(&0) {
            return Err(format!("{}: not the US executable the Chinese menus were made for", eboot.display()));
        }
        s.push_str(&format!("{va} {} {}\n", orig.iter().map(|x| format!("{x:02x}")).collect::<String>(), e[1].as_str().unwrap_or("")));
    }
    // textures inside the EBOOT (the boot screen's logo): drawn from the player's EBOOT and the patch's files,
    // written as entries for the blocks that change
    let hexs = |b: &[u8]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
    for t in recipe["eboot_art"].as_array().map(|v| v.as_slice()).unwrap_or(&[]) {
        let (name, va) = (t["name"].as_str().unwrap_or(""), t["va"].as_str().unwrap_or(""));
        let v = u64::from_str_radix(va, 16).map_err(err)?;
        let (off, sv, _) = segs.iter().find(|(_, sv, fs_)| *sv <= v && v < sv + fs_).ok_or_else(|| format!("{va}: not in the EBOOT"))?;
        let o = (off + v - sv) as usize;
        let hdr = b.get(o..o + 128).ok_or_else(|| format!("{va}: outside the EBOOT"))?;
        let h = u32::from_le_bytes(hdr[12..16].try_into().unwrap()) as usize;
        let w = u32::from_le_bytes(hdr[16..20].try_into().unwrap()) as usize;
        let bs = if &hdr[84..88] == b"DXT1" { 8 } else { 16 };
        let tex = b.get(o..o + 128 + w.div_ceil(4) * h.div_ceil(4) * bs).ok_or_else(|| format!("{va}: outside the EBOOT"))?;
        let new = art(tex, None, t["ops"].as_array().ok_or("bad recipe: eboot_art")?, labels, load).map_err(|e| format!("{name}: {e}"))?;
        if sha1(&new) != t["out"].as_str().unwrap_or("") {
            return Err(format!("{name}: not the US executable the Chinese edition was made for"));
        }
        let mut i = 0;
        while i < new.len() {
            if new[i] == tex[i] {
                i += 1;
                continue;
            }
            let mut j = i;
            while j < new.len() && j - i < 4096 && (new[j] != tex[j] || new[j..new.len().min(j + 8)] != tex[j..new.len().min(j + 8)]) {
                j += 1;
            }
            s.push_str(&format!("{:08x} {} {}\n", v as usize + i, hexs(&tex[i..j]), hexs(&new[i..j])));
            i = j;
        }
    }
    fs::write(out, s).map_err(err)?;
    Ok(text.len())
}

/// translation-cn/: beside the game folder, like the English layer of the Kenzan launcher
pub fn dir(data: &Path) -> PathBuf {
    let g = crate::import::game_dir(data);
    g.parent().map(|p| p.join("translation-cn")).unwrap_or_else(|| data.join("translation-cn"))
}

/// The SHA-1 of the recipe this launcher carries (note_recipe, at start): Chinese files built from another recipe
/// (an update brought a new one) are out of date and are built again.
static RECIPE_SHA: std::sync::OnceLock<String> = std::sync::OnceLock::new();

pub fn note_recipe(lay: &crate::layout::Layout) {
    if let Ok(b) = fs::read(recipe_path(lay)) {
        let _ = RECIPE_SHA.set(sha1(&b));
    }
}

fn built_with(data: &Path) -> Option<String> {
    let t = fs::read_to_string(dir(data).join(DONE)).ok()?;
    Some(t.lines().find_map(|l| l.strip_prefix("recipe ")).unwrap_or("").to_string())
}

pub fn ready(data: &Path) -> bool {
    match (built_with(data), RECIPE_SHA.get()) {
        (None, _) => false,
        (Some(b), Some(want)) => &b == want,
        (Some(_), None) => true,
    }
}

/// built, but from another recipe than this launcher's
pub fn stale(data: &Path) -> bool {
    built_with(data).is_some() && !ready(data)
}

/// install() on a thread: the job's progress and log, as the other install steps
pub fn install_job(lay: crate::layout::Layout, pkg: PathBuf, p: Shared) {
    let r = install(&lay, &pkg, &p);
    if let Ok(mut g) = p.lock() {
        g.done = true;
        match &r {
            Ok(m) => {
                g.frac = 1.0;
                g.step = m.clone();
                g.log.push(m.clone());
            }
            Err(e) => {
                g.log.push(format!("ERROR: {e}"));
                g.error = Some(e.clone());
            }
        }
    }
    crate::install::save_log(&lay.data, &p, None);
}

/// the install step: `pkg` = 美希命's Chinese update PKG
pub fn install(lay: &crate::layout::Layout, pkg: &Path, p: &Shared) -> Result<String, String> {
    set_p(p, "Reading the Chinese patch…", 0.01);
    let recipe = load_recipe(&recipe_path(lay))?;
    check_pkg(&recipe, pkg)?;
    let usr = lay.game().join("PS3_GAME/USRDIR");
    let (_, eboot) = lay.mode("30", crate::lang::Lang::En);
    let base = dir(&lay.data);
    let free = fs4::available_space(base.parent().unwrap_or(&lay.data)).map_err(err)?;
    if free < 1_500_000_000 {
        return Err(format!("not enough space: {:.1} GB free, about 1.5 GB needed", free as f64 / 1e9));
    }
    let msg = build(&recipe, &usr, pkg, &eboot, &base, p)?;
    // which recipe built these files (ready)
    let sha = sha1(&fs::read(recipe_path(lay)).map_err(err)?);
    let mut f = fs::OpenOptions::new().append(true).open(base.join(DONE)).map_err(err)?;
    writeln!(f, "recipe {sha}").map_err(err)?;
    Ok(msg)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Arc, Mutex};

    /// An encrypted hand-copied game is told apart (its EBOOT.BIN is no SELF), and the message is in the Chinese table.
    #[test]
    fn encrypted_game_told() {
        let d = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-encrypted");
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        assert!(!game_decrypted(&d), "no EBOOT.BIN");
        fs::write(d.join("EBOOT.BIN"), [0x9du8, 0x41, 0x07, 0xe2, 0, 0, 0, 0]).unwrap();
        assert!(!game_decrypted(&d), "noise");
        fs::write(d.join("EBOOT.BIN"), b"SCE\0\0\0\0\x02").unwrap();
        assert!(game_decrypted(&d), "SELF");
        fs::remove_dir_all(&d).unwrap();
        crate::i18n::set_zh(true);
        let m = "the installed game's files are encrypted (copied from an ISO that was not decrypted): \
                 decrypt the ISO, then install it from the Install tab";
        assert!(crate::i18n::tr(m).starts_with("已安装"), "{}", crate::i18n::tr(m));
    }

    /// DS_TEST_RECIPE=<cn_build.json> DS_TEST_USRDIR=<the US game's USRDIR> DS_TEST_PKG=<the CN PKG>
    /// DS_TEST_EBOOT=<EBOOT.elf> DS_TEST_OUT=<scratch folder>: the whole layer built and checked by its SHA-1s.
    #[test]
    fn build_layer() {
        let (Ok(r), Ok(u), Ok(k), Ok(e), Ok(o)) = (
            std::env::var("DS_TEST_RECIPE"),
            std::env::var("DS_TEST_USRDIR"),
            std::env::var("DS_TEST_PKG"),
            std::env::var("DS_TEST_EBOOT"),
            std::env::var("DS_TEST_OUT"),
        ) else { return };
        let recipe = load_recipe(Path::new(&r)).unwrap();
        check_pkg(&recipe, Path::new(&k)).unwrap();
        let p: Shared = Arc::new(Mutex::new(Default::default()));
        let m = build(&recipe, Path::new(&u), Path::new(&k), Path::new(&e), &PathBuf::from(&o).join("translation-cn"), &p);
        assert!(m.is_ok(), "{m:?}");
    }

    #[test]
    fn dxt_round_trip_of_a_flat_block() {
        let px = [[200, 100, 50, 255]; 16];
        let e = encode(5, &px);
        let d = decode(5, &e);
        assert_eq!(d[0][3], 255);
        let e = encode(1, &px);
        let d = decode(1, &e[..8]);
        assert_eq!(d[5], [197, 101, 49, 255]);
    }
}
