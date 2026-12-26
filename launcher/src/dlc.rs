//! (2026-12-26) DLC: the player's own DLC packages for the US game, unpacked where a PS3 puts them, under the
//! game's data folder on the virtual HDD (work/hdd0/game/BLUS30826/USRDIR).
//!
//! Yakuza: Dead Souls has two DLC packs (UP0177-BLUS30826_00-YAKUZADEADSOULS1/2): costumes and missions. Each is a
//! paid-licence data/dlc_N.edat plus plain data/patch/N records -- the same records the Japanese release got in its
//! free updates. The game asks sceNpDrmIsAvailable for the .edat files (the engine answers yes) and then reads the
//! records; it never opens the .edat, so no licence file (.rap) is needed. Tested headless: the records are read,
//! the menu Online features > Network info lists the content, also when the DLC is unpacked before the game's first
//! boot (its copy of the disc to the HDD still runs).
//!
//! A PKG is read as RPCS3 does: a retail ("finalized") package with AES-128-CTR under the public PS3 package key, a
//! homebrew ("debug") one with a SHA-1 keystream (engine/tools/pkg_extract.py does both).

use crate::install::Shared;
use aes::cipher::{generic_array::GenericArray, BlockEncrypt, KeyInit};
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

const TITLE: &str = "BLUS30826";
/// The public key of retail PS3 packages (as in engine/tools/pkg_extract.py)
const PS3_GPKG_KEY: [u8; 16] = [0x2e, 0x7b, 0x71, 0xd7, 0xc9, 0xc9, 0xa1, 0x4e, 0xa3, 0x22, 0x1f, 0x18, 0x88, 0x28, 0xb8, 0xf8];

fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

fn set(p: &Shared, step: &str, frac: f32) {
    if let Ok(mut g) = p.lock() {
        g.step = step.to_string();
        g.frac = frac;
        g.log.push(step.to_string());
    }
}

fn note(p: &Shared, line: String) {
    if let Ok(mut g) = p.lock() {
        g.log.push(line);
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Keys {
    Retail,
    Debug,
}

pub struct Pkg {
    f: fs::File,
    data_off: u64,
    qa: [u8; 16],
    riv: [u8; 16],
    keys: Keys,
    pub content_id: String,
    /// (name as in the package, offset in the data area, size), files only
    pub files: Vec<(String, u64, u64)>,
}

impl Pkg {
    pub fn open(path: &Path) -> Result<Pkg, String> {
        let mut f = fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut h = [0u8; 0x80];
        f.read_exact(&mut h).map_err(|_| "not a PS3 PKG (too short)".to_string())?;
        if &h[..4] != b"\x7fPKG" {
            return Err("not a PS3 PKG".into());
        }
        let be32 = |o: usize| u32::from_be_bytes(h[o..o + 4].try_into().unwrap());
        let be64 = |o: usize| u64::from_be_bytes(h[o..o + 8].try_into().unwrap());
        let retail = u16::from_be_bytes([h[4], h[5]]) & 0x8000 != 0;
        let items = be32(0x14) as u64;
        let (data_off, data_size) = (be64(0x20), be64(0x28));
        let content_id = String::from_utf8_lossy(&h[0x30..0x54]).trim_end_matches('\0').to_string();
        let (mut qa, mut riv) = ([0u8; 16], [0u8; 16]);
        qa.copy_from_slice(&h[0x60..0x70]);
        riv.copy_from_slice(&h[0x70..0x80]);
        let first = if retail { Keys::Retail } else { Keys::Debug };
        let mut last = String::new();
        for keys in [first, if retail { Keys::Debug } else { Keys::Retail }] {
            let mut p = Pkg { f: f.try_clone().map_err(err)?, data_off, qa, riv, keys, content_id: content_id.clone(), files: vec![] };
            match p.table(items, data_size) {
                Ok(()) => return Ok(p),
                Err(e) => last = e,
            }
        }
        Err(last)
    }

    fn table(&mut self, items: u64, data_size: u64) -> Result<(), String> {
        let t = self.read(0, (items * 0x20 + (1 << 20)).min(data_size))?;
        for i in 0..items as usize {
            let e = t.get(i * 0x20..i * 0x20 + 0x20).ok_or("PKG table cut short")?;
            let no = u32::from_be_bytes(e[0..4].try_into().unwrap()) as usize;
            let ns = u32::from_be_bytes(e[4..8].try_into().unwrap()) as usize;
            let fo = u64::from_be_bytes(e[8..16].try_into().unwrap());
            let size = u64::from_be_bytes(e[16..24].try_into().unwrap());
            let kind = e[27];   // low byte of the flags: 4 = a folder
            let name = t.get(no..no + ns).ok_or("PKG name outside its table")?;
            if name.is_empty() || name.iter().any(|&c| !(0x20..0x7F).contains(&c)) {
                return Err("this PKG's file table does not decrypt".into());
            }
            if kind != 4 {
                self.files.push((String::from_utf8_lossy(name).to_string(), fo, size));
            }
        }
        Ok(())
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
        match self.keys {
            Keys::Retail => {
                let aes = aes::Aes128::new(GenericArray::from_slice(&PS3_GPKG_KEY));
                let base = u128::from_be_bytes(self.riv);
                for (i, blk) in buf.chunks_mut(16).enumerate() {
                    let mut c = GenericArray::clone_from_slice(&base.wrapping_add((sb + i as u64) as u128).to_be_bytes());
                    aes.encrypt_block(&mut c);
                    for (x, y) in blk.iter_mut().zip(c.iter()) {
                        *x ^= y;
                    }
                }
            }
            Keys::Debug => {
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
            }
        }
        let end = (skip + len as usize).min(buf.len());
        buf.truncate(end);
        buf.drain(..skip.min(end));
        Ok(buf)
    }
}

/// The game's data folder on the virtual HDD, where DLC goes.
pub fn dlc_dir(work: &Path) -> PathBuf {
    work.join("hdd0/game").join(TITLE).join("USRDIR")
}

/// The DLC packs unpacked now: the numbers N of data/dlc_N.edat.
pub fn installed(work: &Path) -> Vec<String> {
    let mut v: Vec<String> = fs::read_dir(dlc_dir(work).join("data"))
        .map(|d| {
            d.filter_map(|e| e.ok())
                .filter_map(|e| {
                    let n = e.file_name().to_string_lossy().to_lowercase();
                    n.strip_prefix("dlc_").and_then(|s| s.strip_suffix(".edat")).map(|s| s.to_string())
                })
                .collect()
        })
        .unwrap_or_default();
    v.sort();
    v
}

/// A package's files under USRDIR, as paths below the game's USRDIR (none that climb out of it).
fn usrdir_files(k: &Pkg) -> Vec<(String, u64, u64)> {
    k.files
        .iter()
        .filter_map(|(n, o, s)| {
            let n = n.replace('\\', "/");
            let rel = n.strip_prefix("USRDIR/").or_else(|| n.strip_prefix("usrdir/"))?;
            let ok = !rel.is_empty() && rel.split('/').all(|c| !c.is_empty() && c != "." && c != "..") && !rel.contains(':');
            ok.then(|| (rel.to_string(), *o, *s))
        })
        .collect()
}

/// Unpack one DLC package into `dir` (the game's USRDIR on the virtual HDD); the number of files written.
pub fn unpack(pkg: &Path, dir: &Path, p: &Shared) -> Result<usize, String> {
    let mut k = Pkg::open(pkg)?;
    if !k.content_id.contains(&format!("-{TITLE}_")) {
        return Err(format!("{}: not DLC for {TITLE} (Yakuza: Dead Souls, US): its content is {}", pkg.display(), k.content_id));
    }
    let files = usrdir_files(&k);
    if files.is_empty() {
        return Err(format!("{}: no game data in this package (is it DLC?)", pkg.display()));
    }
    note(p, format!("{}: {} files", k.content_id, files.len()));
    for (rel, off, size) in &files {
        let data = k.read(*off, *size)?;
        if data.len() as u64 != *size {
            return Err(format!("{}: {rel} is cut short (a damaged download?)", pkg.display()));
        }
        let dst = dir.join(rel);
        fs::create_dir_all(dst.parent().unwrap()).map_err(|e| format!("{}: {e}", dst.display()))?;
        let tmp = dst.with_extension("dlc-new");
        fs::write(&tmp, &data).map_err(|e| format!("{}: {e}", tmp.display()))?;
        fs::rename(&tmp, &dst).map_err(|e| format!("{}: {e}", dst.display()))?;
    }
    Ok(files.len())
}

/// The DLC install, on its own thread (as install::run): every package in `pkgs`, into the virtual HDD of `work`.
pub fn run(data: PathBuf, work: PathBuf, pkgs: Vec<PathBuf>, p: Shared) {
    let dir = dlc_dir(&work);
    let mut r: Result<(), String> = Ok(());
    let n = pkgs.len().max(1);
    for (i, pkg) in pkgs.iter().enumerate() {
        set(&p, &format!("Installing DLC ({}/{n})…", i + 1), i as f32 / n as f32);
        if let Err(e) = unpack(pkg, &dir, &p) {
            r = Err(e);
            break;
        }
    }
    if r.is_ok() {
        set(&p, &format!("DLC installed: {}", installed(&work).join(", ")), 1.0);
    }
    crate::install::save_log(&data, &p, r.as_ref().err());
    if let Ok(mut g) = p.lock() {
        g.done = true;
        g.error = r.err();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// DS_TEST_DLC=<a DLC .pkg> [DS_TEST_DLC_REF=<the same package extracted by pkg_extract.py>]: its files unpack
    /// (into target/test-dlc), byte for byte as the reference extraction.
    #[test]
    fn unpack_dlc() {
        let Ok(pkg) = std::env::var("DS_TEST_DLC") else { return };
        let d = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-dlc");
        let _ = fs::remove_dir_all(&d);
        let p: Shared = Default::default();
        let n = unpack(Path::new(&pkg), &d, &p).expect("unpack");
        assert!(n > 0);
        for l in p.lock().unwrap().log.iter() {
            println!("{l}");
        }
        if let Ok(r) = std::env::var("DS_TEST_DLC_REF") {
            let r = Path::new(&r).join("USRDIR");
            let mut checked = 0;
            for e in walk(&r) {
                let rel = e.strip_prefix(&r).unwrap();
                assert_eq!(fs::read(&e).unwrap(), fs::read(d.join(rel)).unwrap(), "{}", rel.display());
                checked += 1;
            }
            assert_eq!(checked, n);
            println!("{checked} files identical to the reference");
        }
        let _ = fs::remove_dir_all(&d);
        // not DLC for this game: refused
        let jp = std::env::var("DS_TEST_PKG").ok();
        if let Some(jp) = jp {
            let e = unpack(Path::new(&jp), &d, &p).unwrap_err();
            println!("{e}");
            assert!(e.contains("not DLC"));
        }
    }

    fn walk(d: &Path) -> Vec<PathBuf> {
        let mut v = vec![];
        for e in fs::read_dir(d).unwrap().flatten() {
            let p = e.path();
            if p.is_dir() { v.extend(walk(&p)) } else { v.push(p) }
        }
        v
    }
}
