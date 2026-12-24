//! The launcher's own language (its window text), apart from the game's (lang.rs).
//!
//! The code keeps writing its text in English; `tr` turns it into the window's language at the
//! moment it is shown. The table below holds every translation, keyed by the English text.
//! A key may hold `{}` holes: then it also matches text the code built with `format!` (a status,
//! a progress step, a message), and what filled each hole is translated in turn ("5 minutes ago"
//! inside "Last session: {}"). In the translation, `{}` takes the holes in order and `{0}`, `{1}`…
//! pick them by number. Text the table lacks is shown as it is, in English.
//!
//! The choice lives in `launcher-language.txt` next to `language.txt` (en or zh); without one, the
//! window follows the system's language. The Chinese face (assets/NotoSerifSC-*.subset.ttf) holds
//! only the characters this table uses: tools/make_launcher_font.py makes it from this file.

use std::cell::RefCell;
use std::collections::HashMap;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};

static ZH: AtomicBool = AtomicBool::new(false);

const FILE: &str = "launcher-language.txt";

pub fn zh() -> bool {
    ZH.load(Ordering::Relaxed)
}

pub fn set_zh(on: bool) {
    ZH.store(on, Ordering::Relaxed);
}

/// The saved choice, else the system's language.
pub fn load(data: &Path) -> bool {
    match std::fs::read_to_string(data.join(FILE)).map(|s| s.trim().to_lowercase()) {
        Ok(s) if s == "zh" || s == "cn" => true,
        Ok(s) if s == "en" => false,
        _ => system_prefers_zh(),
    }
}

pub fn save(data: &Path, zh: bool) -> std::io::Result<()> {
    std::fs::write(data.join(FILE), if zh { "zh\n" } else { "en\n" })
}

#[cfg(windows)]
fn system_prefers_zh() -> bool {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetUserDefaultUILanguage() -> u16;
    }
    // LANGID: the low 10 bits are the primary language; 0x04 is Chinese
    (unsafe { GetUserDefaultUILanguage() } & 0x3ff) == 0x04
}

#[cfg(not(windows))]
fn system_prefers_zh() -> bool {
    ["LC_ALL", "LC_MESSAGES", "LANG"]
        .iter()
        .filter_map(|k| std::env::var(k).ok().filter(|v| !v.is_empty()))
        .next()
        .map(|v| v.to_lowercase().starts_with("zh"))
        .unwrap_or(false)
}

/// `RichText::new` in the window's language: main.rs takes this one in place of egui's, so every
/// literal it shows goes through `tr` without a change at each call.
pub struct RichText;

impl RichText {
    #[allow(clippy::new_ret_no_self)]
    pub fn new(s: impl Into<String>) -> eframe::egui::RichText {
        eframe::egui::RichText::new(tr(s.into()))
    }
}

/// The text in the window's language.
pub fn tr(s: impl AsRef<str>) -> String {
    let s = s.as_ref();
    if !zh() || s.is_empty() {
        return s.to_string();
    }
    thread_local! {
        static MEMO: RefCell<HashMap<String, String>> = RefCell::new(HashMap::new());
    }
    if let Some(hit) = MEMO.with(|m| m.borrow().get(s).cloned()) {
        return hit;
    }
    let out = lookup(s, 0).unwrap_or_else(|| s.to_string());
    MEMO.with(|m| {
        let mut m = m.borrow_mut();
        if m.len() > 4096 {
            m.clear();
        }
        m.insert(s.to_string(), out.clone());
    });
    out
}

struct Tables {
    exact: HashMap<&'static str, &'static str>,
    /// keys with holes, split at them; the longest literal text first, so the most specific wins
    holes: Vec<(Vec<&'static str>, &'static str)>,
}

fn tables() -> &'static Tables {
    static T: std::sync::OnceLock<Tables> = std::sync::OnceLock::new();
    T.get_or_init(|| {
        let mut exact = HashMap::new();
        let mut holes = vec![];
        for &(en, zh) in TABLE {
            if en.contains("{}") {
                holes.push((en.split("{}").collect::<Vec<_>>(), zh));
            } else {
                exact.insert(en, zh);
            }
        }
        holes.sort_by_key(|(parts, _): &(Vec<&str>, &str)| std::cmp::Reverse(parts.iter().map(|p| p.len()).sum::<usize>()));
        Tables { exact, holes }
    })
}

fn lookup(s: &str, depth: u32) -> Option<String> {
    let t = tables();
    if let Some(z) = t.exact.get(s) {
        return Some(z.to_string());
    }
    if depth > 2 {
        return None;
    }
    for (parts, zh) in &t.holes {
        if let Some(caps) = fit(s, parts) {
            let caps: Vec<String> = caps.iter().map(|c| lookup(c, depth + 1).unwrap_or_else(|| c.to_string())).collect();
            return Some(fill(zh, &caps));
        }
    }
    None
}

/// What fills each hole when `s` fits the pieces (the first way it fits, holes as short as can be).
fn fit<'a>(s: &'a str, parts: &[&str]) -> Option<Vec<&'a str>> {
    let (first, last) = (parts[0], parts[parts.len() - 1]);
    if !s.starts_with(first) || !s.ends_with(last) || s.len() < first.len() + last.len() {
        return None;
    }
    let body = &s[first.len()..s.len() - last.len()];
    let mut caps = vec![];
    let mut rest = body;
    for mid in &parts[1..parts.len() - 1] {
        let at = rest.find(mid)?;
        caps.push(&rest[..at]);
        rest = &rest[at + mid.len()..];
    }
    caps.push(rest);
    if caps.iter().any(|c| c.is_empty()) {
        return None;
    }
    Some(caps)
}

fn fill(zh: &str, caps: &[String]) -> String {
    let mut out = zh.to_string();
    if (0..caps.len()).any(|i| zh.contains(&format!("{{{i}}}"))) {
        for (i, c) in caps.iter().enumerate() {
            out = out.replace(&format!("{{{i}}}"), c);
        }
    } else {
        for c in caps {
            out = out.replacen("{}", c, 1);
        }
    }
    out
}

include!("i18n_zh.rs");

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn holes_and_numbers_agree() {
        let mut seen = std::collections::HashSet::new();
        for &(en, zh) in TABLE {
            assert!(seen.insert(en), "twice in the table: {en:?}");
            let n = en.matches("{}").count();
            let m = if (0..n).any(|i| zh.contains(&format!("{{{i}}}"))) {
                (0..n).filter(|i| zh.contains(&format!("{{{i}}}"))).count()
            } else {
                zh.matches("{}").count()
            };
            assert_eq!(n, m, "holes differ: {en:?} -> {zh:?}");
        }
    }

    #[test]
    fn fills_holes() {
        set_zh(true);
        assert_eq!(tr("Last session: 5 minutes ago"), "上次游玩：5 分钟前");
        assert_eq!(tr("Last session: today 21:05"), "上次游玩：today 21:05");
        assert_eq!(tr("Port ready · 60 FPS"), "移植版就绪 · 60 FPS");
        assert_eq!(tr("not in the table"), "not in the table");
    }

    /// Every literal the window code passes to `tr` (and to the helpers that call it) is in the table.
    #[test]
    fn literals_are_translated() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut missing = vec![];
        for f in ["main.rs", "art.rs"] {
            let src = std::fs::read_to_string(dir.join(f)).unwrap();
            for head in ["tr(\"", "section(ui, \"", "row(ui, \"", "path_row(ui, \"", "tab(ui, \"", "RichText::new(\"", "button(\"", "Button::new(\""] {
                for (at, _) in src.match_indices(head) {
                    if src[..at].chars().next_back().is_some_and(|c| c.is_alphanumeric() || c == '_') {
                        continue; // set_str(…), path_row(…) under row(…): another function
                    }
                    let rest = &src[at + head.len()..];
                    let mut lit = String::new();
                    let mut it = rest.chars();
                    while let Some(c) = it.next() {
                        match c {
                            '"' => break,
                            '\\' => match it.next() {
                                Some('\n') | Some('\r') => {
                                    for c2 in it.by_ref() {
                                        if !c2.is_whitespace() {
                                            lit.push(c2);
                                            break;
                                        }
                                    }
                                }
                                Some('n') => lit.push('\n'),
                                Some(o) => lit.push(o),
                                None => {}
                            },
                            c => lit.push(c),
                        }
                    }
                    let known = TABLE.iter().any(|(en, _)| *en == lit) || lit.chars().all(|c| !c.is_alphabetic());
                    if !known {
                        missing.push(lit);
                    }
                }
            }
        }
        assert!(missing.is_empty(), "not in the table: {missing:#?}");
    }
}
