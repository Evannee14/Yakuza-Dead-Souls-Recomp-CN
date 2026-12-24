/* vk_overlay_i18n -- see vk_overlay_i18n.h. */
#include "imgui.h"
#include "vk_overlay_i18n.h"

#include <float.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <string>
#include <unordered_map>
#include <vector>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#endif

struct TrRow { const char* en; const char* zh; };
static const TrRow kZh[] = {
#include "vk_overlay_i18n_zh.inc"
};

bool vk_ov_zh(void)
{
    static int zh = -1;
    if (zh < 0) { const char* e = getenv("PS3_UI_LANG"); zh = e && (e[0] == 'z' || e[0] == 'Z') && (e[1] == 'h' || e[1] == 'H'); }
    return zh != 0;
}

typedef std::vector<std::string> Parts;
struct TrPattern { Parts lit; const char* zh; };   /* the literals round the holes: lit[0] {} lit[1] {} ... */

static const std::unordered_map<std::string, const char*>& exact(void)
{
    static const std::unordered_map<std::string, const char*> m = [] {
        std::unordered_map<std::string, const char*> r;
        for (const TrRow& k : kZh) if (!strstr(k.en, "{}")) r.emplace(k.en, k.zh);
        return r;
    }();
    return m;
}
static const std::vector<TrPattern>& patterns(void)
{
    static const std::vector<TrPattern> v = [] {
        std::vector<TrPattern> r;
        for (const TrRow& k : kZh) {
            if (!strstr(k.en, "{}")) continue;
            TrPattern p; p.zh = k.zh;
            const char* s = k.en;
            while (const char* h = strstr(s, "{}")) { p.lit.emplace_back(s, h); s = h + 2; }
            p.lit.emplace_back(s);
            r.push_back(p);
        }
        return r;
    }();
    return v;
}

/* the holes of `s` under a pattern; a hole is never empty */
static bool match(const TrPattern& p, const std::string& s, Parts& holes)
{
    holes.clear();
    const size_t n = p.lit.size();
    if (s.compare(0, p.lit[0].size(), p.lit[0])) return false;
    size_t at = p.lit[0].size();
    for (size_t i = 1; i < n; i++) {
        const std::string& l = p.lit[i];
        size_t e;
        if (i == n - 1) {
            if (s.size() < at + 1 + l.size() || s.compare(s.size() - l.size(), l.size(), l)) return false;
            e = s.size() - l.size();
        } else {
            e = at < s.size() ? s.find(l, at + 1) : std::string::npos;
            if (e == std::string::npos) return false;
        }
        holes.push_back(s.substr(at, e - at));
        at = e + l.size();
    }
    return true;
}

static bool has_letters(const std::string& s)
{
    for (char c : s) if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')) return true;
    return false;
}

static bool lookup(const std::string& s, std::string& out, int depth);
/* a part of a longer text: translated, or nothing to translate in it (a number) */
static bool part(const std::string& s, std::string& out, int depth)
{
    if (lookup(s, out, depth)) return true;
    out = s;
    return !has_letters(s);
}
static bool lookup(const std::string& s, std::string& out, int depth)
{
    if (s.empty() || depth > 6) return false;
    const auto& ex = exact();
    const auto it = ex.find(s);
    if (it != ex.end()) { out = it->second; return true; }
    const size_t id = s.find("##");
    if (id != std::string::npos && id > 0) {
        if (!lookup(s.substr(0, id), out, depth + 1)) return false;
        out += s.substr(id);
        return true;
    }
    if (!has_letters(s)) return false;
    Parts holes;
    for (const TrPattern& p : patterns()) {
        if (!match(p, s, holes)) continue;
        for (std::string& h : holes) { std::string t; if (lookup(h, t, depth + 1)) h = t; }
        out.clear();
        size_t next = 0;
        for (const char* z = p.zh; *z; z++) {
            if (z[0] == '{' && z[1] == '}') { if (next < holes.size()) out += holes[next]; next++; z++; }
            else if (z[0] == '{' && z[1] >= '0' && z[1] <= '9' && z[2] == '}') { const size_t k = (size_t)(z[1] - '0'); if (k < holes.size()) out += holes[k]; z += 2; }
            else out += *z;
        }
        return true;
    }
    /* "a: b", "a, b" and "a and b", when every part is known */
    static const struct { const char* en; const char* zh; } kSep[] = { { ", ", "、" }, { ": ", "：" }, { " and ", " 和 " } };
    for (const auto& k : kSep) {
        const size_t at = s.find(k.en);
        if (at == std::string::npos || !at) continue;
        std::string a, b;
        if (!part(s.substr(0, at), a, depth + 1) || !part(s.substr(at + strlen(k.en)), b, depth + 1)) continue;
        out = a + k.zh + b;
        return true;
    }
    return false;
}

static std::unordered_map<std::string, std::string>& memo(void) { static std::unordered_map<std::string, std::string> m; return m; }

void vk_ov_tr_frame(void) { if (memo().size() > 4096) memo().clear(); }

const char* vk_ov_tr(const char* s)
{
    if (!s || !*s || !vk_ov_zh()) return s;
    auto r = memo().try_emplace(s);
    if (r.second) { std::string t; r.first->second = lookup(r.first->first, t, 0) ? t : r.first->first; }
    return r.first->second.c_str();
}

const char* vk_ov_trf(const char* fmt, ...)
{
    char b[1024];
    va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof b, fmt, ap); va_end(ap);
    if (vk_ov_zh()) return vk_ov_tr(b);
    return memo().try_emplace(b, b).first->second.c_str();
}

/* one UTF-8 character: its length, its code point */
static int u8(const char* s, unsigned* cp)
{
    const unsigned char* p = (const unsigned char*)s;
    int n = p[0] < 0x80 ? 1 : (p[0] & 0xE0) == 0xC0 ? 2 : (p[0] & 0xF0) == 0xE0 ? 3 : (p[0] & 0xF8) == 0xF0 ? 4 : 1;
    unsigned c = n == 1 ? p[0] : p[0] & (0x7Fu >> n);
    for (int i = 1; i < n; i++) { if ((p[i] & 0xC0) != 0x80) { *cp = p[0]; return 1; } c = c << 6 | (p[i] & 0x3Fu); }
    *cp = c;
    return n;
}
static bool wide(unsigned c) { return (c >= 0x2E80 && c <= 0xD7FF) || (c >= 0xF900 && c <= 0xFAFF) || (c >= 0xFF00 && c <= 0xFFEF) || c >= 0x20000; }
bool vk_ov_cjk(const char* s)
{
    unsigned c;
    for (; s && *s; s += u8(s, &c)) { u8(s, &c); if (wide(c)) return true; }
    return false;
}

std::string vk_ov_wrap(ImFont* f, float size, const char* s, float w)
{
    if (!s) return std::string();
    if (w <= 0.0f || !vk_ov_cjk(s)) return s;
    w -= 1.0f;   /* rounding: ImGui, given the same width, must not break the line again */
    /* never the first of a line: closing marks */
    auto closes = [](unsigned c) {
        static const unsigned k[] = { 0x3001, 0x3002, 0x300B, 0x300D, 0x300F, 0x3011, 0x2019, 0x201D, 0x2026, 0xFF01, 0xFF09, 0xFF0C, 0xFF1A, 0xFF1B, 0xFF1F,
                                      ',', '.', '!', '?', ')', ':', ';', '%' };
        for (unsigned x : k) if (x == c) return true;
        return false;
    };
    auto opens = [](unsigned c) { return c == 0x300A || c == 0x300C || c == 0x300E || c == 0x3010 || c == 0x2018 || c == 0x201C || c == 0xFF08 || c == '('; };
    std::string out;
    float x = 0.0f;
    for (const char* p = s; *p;) {
        unsigned c;
        int n = u8(p, &c);
        if (c == '\n') { out += '\n'; x = 0.0f; p += n; continue; }
        /* a unit that stays together: one wide character, or a word; with the marks round it */
        const char* e = p;
        unsigned last = 0;
        for (;;) {
            unsigned d;
            const int m = u8(e, &d);
            if (!*e || d == '\n') break;
            if (e > p && !closes(d) && !opens(last) && (wide(d) || wide(last) || d == ' ' || last == ' ')) break;
            last = d;
            e += m;
        }
        const float uw = f->CalcTextSizeA(size, FLT_MAX, 0.0f, p, e).x;
        if (x > 0.0f && x + uw > w) {
            out += '\n';
            x = 0.0f;
            if (c == ' ') { p = e; continue; }
        }
        out.append(p, e);
        x += uw;
        p = e;
    }
    return out;
}

/* a font file read once: three faces share the two files (about 37 MB) for the session */
static void* font_file(const char* path, int* size)
{
    static std::unordered_map<std::string, std::vector<char>> files;
    auto r = files.try_emplace(path);
    std::vector<char>& d = r.first->second;
    if (r.second) {
        if (FILE* f = fopen(path, "rb")) {
            fseek(f, 0, SEEK_END);
            const long n = ftell(f);
            fseek(f, 0, SEEK_SET);
            if (n > 0) { d.resize((size_t)n); if (fread(d.data(), 1, (size_t)n, f) != (size_t)n) d.clear(); }
            fclose(f);
        }
    }
    *size = (int)d.size();
    return d.empty() ? NULL : d.data();
}

void vk_ov_add_cjk(float px, bool bold)
{
    char dir[600];
#ifdef _WIN32
    char win[MAX_PATH] = "C:\\Windows";
    GetWindowsDirectoryA(win, sizeof win);
    snprintf(dir, sizeof dir, "%s\\Fonts\\", win);
    static const char* const reg[] = { "msyh.ttc", "Deng.ttf", "simhei.ttf", "simsun.ttc", "msjh.ttc", "YuGothM.ttc", "meiryo.ttc", "msgothic.ttc" };
    static const char* const bld[] = { "msyhbd.ttc", "Dengb.ttf", "msyh.ttc", "simhei.ttf", "simsun.ttc", "msjhbd.ttc", "YuGothB.ttc", "meiryob.ttc", "msgothic.ttc" };
#else
    snprintf(dir, sizeof dir, "/usr/share/fonts/");
    static const char* const reg[] = { "opentype/noto/NotoSansCJK-Regular.ttc", "noto-cjk/NotoSansCJK-Regular.ttc", "truetype/wqy/wqy-microhei.ttc" };
    static const char* const bld[] = { "opentype/noto/NotoSansCJK-Bold.ttc", "noto-cjk/NotoSansCJK-Bold.ttc", "truetype/wqy/wqy-microhei.ttc" };
#endif
    const char* const* list = bold ? bld : reg;
    const int n = bold ? (int)(sizeof bld / sizeof *bld) : (int)(sizeof reg / sizeof *reg);
    for (int i = 0; i < n; i++) {
        char p[900];
        snprintf(p, sizeof p, "%s%s", dir, list[i]);
        int size = 0;
        void* d = font_file(p, &size);
        if (!d) continue;
        ImFontConfig c;
        c.MergeMode = true;
        c.FontDataOwnedByAtlas = false;
        if (ImGui::GetIO().Fonts->AddFontFromMemoryTTF(d, size, px, &c)) {
            fprintf(stderr, "[overlay] Chinese and Japanese characters (%s): %s\n", bold ? "bold" : "regular", list[i]);
            return;
        }
    }
    fprintf(stderr, "[overlay] no font with Chinese and Japanese characters found\n");
}
