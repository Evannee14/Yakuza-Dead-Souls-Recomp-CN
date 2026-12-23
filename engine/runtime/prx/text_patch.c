/*
 * PS3_TEXT_PATCH (text_patch.h): the file is read once, at the first apply, and kept.
 *
 *     kenzan-text-patch 1
 *     [EBOOT]
 *     10065ec0 <orig hex> <new hex>
 *     [mng_mahjong_ps3_release_masspro]
 *     00105ae0 <orig hex> <new hex>
 *
 * Callers run before the guest's own threads touch the data (the executable at boot, a module
 * inside lv2's load under its lock), so the one-time read needs no lock of its own.
 */
#include "text_patch.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern uint8_t* vm_base;

typedef struct {
    uint32_t addr, len;
    uint8_t* orig;   /* len bytes, then len bytes of the replacement */
} tp_entry;

typedef struct {
    char      name[96];
    tp_entry* e;
    uint32_t  n, cap;
} tp_section;

static tp_section* s_sec;
static uint32_t    s_nsec;
static int         s_loaded;

static int hexval(int c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* A hex run at *p into out (at most max bytes); returns its length in bytes, -1 if malformed. */
static int hexrun(const char** p, uint8_t* out, size_t max)
{
    const char* s = *p;
    while (*s == ' ' || *s == '\t') s++;
    size_t n = 0;
    while (hexval(s[0]) >= 0) {
        if (hexval(s[1]) < 0 || n >= max) return -1;
        out[n++] = (uint8_t)(hexval(s[0]) << 4 | hexval(s[1]));
        s += 2;
    }
    *p = s;
    return (int)n;
}

static void tp_load(void)
{
    s_loaded = 1;
    const char* path = getenv("PS3_TEXT_PATCH");
    if (!path || !*path) return;
    FILE* f = fopen(path, "rb");
    if (!f) {
        fprintf(stderr, "[textpatch] cannot open %s\n", path);
        return;
    }
    static char line[1 << 16];
    static uint8_t buf[2][1 << 15];
    int magic = 0, bad = 0;
    tp_section* cur = NULL;
    while (fgets(line, sizeof line, f)) {
        char* hash = strchr(line, '#');
        if (hash) *hash = 0;
        char* s = line;
        while (*s == ' ' || *s == '\t' || *s == '\r' || *s == '\n') s++;
        if (!*s) continue;
        if (!magic) {   /* the first line that is not blank or a comment */
            if (strncmp(s, "kenzan-text-patch 1", 19) != 0) {
                fprintf(stderr, "[textpatch] %s: not a text patch (format 1)\n", path);
                break;
            }
            magic = 1;
            continue;
        }
        if (*s == '[') {
            char* e = strchr(s, ']');
            if (!e) { bad++; continue; }
            *e = 0;
            tp_section* ns = (tp_section*)realloc(s_sec, (s_nsec + 1) * sizeof *s_sec);
            if (!ns) break;
            s_sec = ns;
            cur = &s_sec[s_nsec++];
            memset(cur, 0, sizeof *cur);
            snprintf(cur->name, sizeof cur->name, "%s", s + 1);
            continue;
        }
        if (!cur) { bad++; continue; }
        char* end;
        unsigned long addr = strtoul(s, &end, 16);
        const char* p = end;
        int a = hexrun(&p, buf[0], sizeof buf[0]);
        int b = hexrun(&p, buf[1], sizeof buf[1]);
        if (end == s || a <= 0 || a != b) { bad++; continue; }
        if (cur->n == cur->cap) {
            uint32_t cap = cur->cap ? cur->cap * 2 : 64;
            tp_entry* ne = (tp_entry*)realloc(cur->e, cap * sizeof *ne);
            if (!ne) break;
            cur->e = ne;
            cur->cap = cap;
        }
        tp_entry* t = &cur->e[cur->n];
        t->orig = (uint8_t*)malloc(2 * (size_t)a);
        if (!t->orig) break;
        memcpy(t->orig, buf[0], a);
        memcpy(t->orig + a, buf[1], a);
        t->addr = (uint32_t)addr;
        t->len = (uint32_t)a;
        cur->n++;
    }
    fclose(f);
    uint32_t total = 0;
    for (uint32_t i = 0; i < s_nsec; i++) total += s_sec[i].n;
    fprintf(stderr, "[textpatch] %s: %u section(s), %u entries%s\n", path, s_nsec, total,
            bad ? " (some lines were not understood and are ignored)" : "");
}

int ps3_text_patch_apply(const char* section, uint32_t base)
{
    if (!s_loaded) tp_load();
    if (!section || !vm_base) return 0;
    for (uint32_t i = 0; i < s_nsec; i++) {
        tp_section* sec = &s_sec[i];
        if (strcmp(sec->name, section) != 0) continue;
        uint32_t done = 0, already = 0, skipped = 0;
        for (uint32_t k = 0; k < sec->n; k++) {
            const tp_entry* t = &sec->e[k];
            const uint64_t ea = (uint64_t)base + t->addr;
            if (ea + t->len > 0x100000000ull) { skipped++; continue; }
            uint8_t* g = vm_base + ea;
            if (memcmp(g, t->orig, t->len) == 0) {
                memcpy(g, t->orig + t->len, t->len);
                done++;
            } else if (memcmp(g, t->orig + t->len, t->len) == 0) {
                already++;
            } else {
                skipped++;
            }
        }
        fprintf(stderr, "[textpatch] [%s] at 0x%08X: %u written, %u already there, %u skipped "
                        "(not the bytes the patch was made for)\n",
                section, base, done, already, skipped);
        return (int)done;
    }
    return 0;
}

int ps3_text_patch_apply_module(const char* file, uint32_t base)
{
    if (!file) return 0;
    const char* b = file;
    for (const char* p = file; *p; p++)
        if (*p == '/' || *p == '\\') b = p + 1;
    char name[96];
    size_t n = 0;
    while (b[n] && b[n] != '.' && n < sizeof name - 1) { name[n] = b[n]; n++; }
    name[n] = 0;
    return ps3_text_patch_apply(name, base);
}
