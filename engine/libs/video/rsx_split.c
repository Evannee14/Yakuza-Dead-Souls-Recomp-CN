/*
 * ps3recomp - (rsx-par) the RSX thread's frame on two threads
 * (PS3RECOMP_RSX_SPLIT, default 1; 0 = one thread, as before).
 *
 * Before: one thread walked the GCM FIFO, ran the register dispatcher on every
 * method word and, at every draw, the draw engine (vertex/index fetch,
 * textures, programs, pipeline, the Vulkan backend's recording). The walk and
 * the dispatch were ~20% of it at the city dock (rsx5 profile b3: walker self
 * 7.6%, dispatch ~13%), the engine the rest.
 *
 * Now the thread that drains (the walker, "A") keeps the walk and runs the
 * dispatcher on an instance of its own; the draw engine runs on an exec thread
 * ("B") on the engine's instance (g.rsx in rsx_draw_engine.c), which follows
 * A's state through a single-producer ring:
 *
 *  - A's instance tracks the 64-byte blocks of regs / vp / constants it writes
 *    (rsx_dispatch.dirty). Before every event, the changed ones are copied into
 *    the ring (a block whose bytes are what B already holds is not sent), so at
 *    every point where B runs engine code, B's regs/vp/constants equal A's --
 *    except the two upload windows' own registers (0x0B80.., 0x1F00..), which
 *    nothing but the dispatcher reads.
 *  - Events are A's dispatcher's sink calls (clear, begin, draw arrays, draw
 *    index array, inline array, end, flip), with the scalars the engine reads
 *    (current_primitive, in_begin_end, pair_packets, vp_gen) and the texture /
 *    misc generation counters (A's instance keeps its own; B writes them into
 *    g_rsx_dsp_tex_gen / g_rsx_dsp_misc_gen before each sink call, so the
 *    engine's caches key on the state they were built from). An inline array's
 *    bytes travel in the event and land in g.rsx.inline_data, where the
 *    engine's sink expects them to stay until END.
 *  - Walker actions (cellGcmSys.c: gcm_split_run) are everything the walk
 *    itself did with a word that is guest-visible -- semaphore releases,
 *    back-end labels, SET_REFERENCE fences, reports, user commands, flip
 *    requests and FIFO flip words, the 2D / memory-copy subchannels. They run on
 *    B in FIFO order, behind the draws before them, so the guest sees a label,
 *    a fence or a flip exactly when everything before it has been executed, as
 *    before.
 *  - A waits for B (rsx_split_wait_labels) before it reads a label for a
 *    semaphore acquire -- only as far as the last queued action, which may be
 *    the release it waits for -- and for everything (rsx_split_sync) at the end
 *    of a drain, so the GET pointer, the fence publication, the ring recycle,
 *    the present, the window pump and every other caller between drains see a
 *    quiet engine, as before.
 *
 * Ownership: the full dispatcher state lives in one instance at a time. A
 * drain that cannot take the split path (a FIFO diagnostic, lean state off,
 * the old live renderer) first gives it back (rsx_split_release: everything
 * queued has run, the whole struct copied over), so the old path continues
 * exactly where the split one stopped; the next split drain takes it again.
 */
#include "rsx_split.h"
#include "rsx_dispatch.h"
#include "rsx_tc.h"

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* rsx_draw_engine.c */
rsx_dispatch* rsx_draw_engine_dsp(void);
int rsx_draw_engine_ready(void);

void (*g_rsx_drain_end_hook)(void);   /* rsx_split.h */

#if defined(_WIN32) || defined(__linux__)   /* (Dead Souls) Linux too, through the engine's win32_compat */
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <intrin.h>
#pragma comment(lib, "synchronization.lib")   /* WaitOnAddress / WakeByAddressSingle */
#define SP_A64 __declspec(align(64))
#define SP_TLS __declspec(thread)
#define SP_THREAD_ID(h) ((unsigned long)GetThreadId(h))
#else
#include "../../runtime/platform/win32_compat.h"
#include <x86intrin.h>
#define SP_A64 __attribute__((aligned(64)))
#define SP_TLS __thread
#define SP_THREAD_ID(h) 0ul
#endif
#include "../../runtime/platform/host_place.h"

_Static_assert(offsetof(rsx_dispatch, vp) == offsetof(rsx_dispatch, regs) + sizeof(u32) * RSX_DSP_NUM_REGS,
               "rsx_split: regs and vp must be one run");
_Static_assert(offsetof(rsx_dispatch, constants) == offsetof(rsx_dispatch, vp) + sizeof(u32) * RSX_DSP_VP_WORDS,
               "rsx_split: vp and constants must be one run");
_Static_assert(RSX_DSP_DIRTY_WORDS < 64, "rsx_split: the summary word");

#define SP_RING  (16u << 20)     /* bytes; a power of two */
#define SP_PUB   (16u << 10)     /* the walker publishes at least every 16 KB (and at every draw's END) */

enum { SP_WRAP = 0, SP_STATE, SP_EVENT, SP_ACT, SP_LIMIT };
enum { EV_CLEAR = 1, EV_BEGIN, EV_END, EV_ARRAYS, EV_INDEX, EV_INLINE, EV_FLIP };

typedef struct { u16 type, kind; u32 size; } sp_hdr;            /* size: the whole record, 8-aligned */
typedef struct { sp_hdr h; u32 n, pad; } sp_state;              /* then n sp_blk */
typedef struct { u32 id, pad; u8 b[RSX_DSP_BLK_BYTES]; } sp_blk;
typedef struct { u32 current_primitive, in_begin_end, pair_packets, vp_gen, tgen, mgen, const_gen, pad; } sp_scal;   /* const_gen: (merge) rsx-vtx's PS3RECOMP_VK_CONST_REUSE */
typedef struct { sp_hdr h; u32 a, b; sp_scal s; u64 dg; } sp_event_rec; /* EV_INLINE: then a bytes; dg: (track C) PS3_RSX_DIGEST=check, the walker's state hash at END (0 = none) */
typedef struct { sp_hdr h; u32 a, b, c, pad; } sp_act_rec;      /* SP_ACT, SP_LIMIT */

static struct {
    int inited, failed, owner;   /* owner 1: the walker's instance holds the state */
    rsx_dispatch* a;             /* the walker's instance */
    u8* ring;
    u8* sent;                    /* what the engine's instance holds (RSX_DSP_BLK_COUNT blocks) */
    HANDLE thread;
    u64 wl, rc, pub;             /* walker: write position, last seen consumed position, last published */
    u64 label_pos;               /* walker: the end of the last queued action */
    u32 tgen, mgen;              /* the walker's instance's generation counters */
    u64 ticks_us;                /* rdtsc ticks per microsecond */
    /* PS3RECOMP_RSX_SPLIT_STATS: per report, walker side */
    u64 n_rec, n_blk, n_same, n_wait, wait_ticks, n_full, n_wake, n_drain;
    unsigned long long t_report;
} s_sp;
static u64 s_sp_dirty[RSX_DSP_DIRTY_WORDS + 1];
/* (track C) PS3_RSX_LBLWAIT: per word of the label window (label base + 0..0xFFFF) the
 * ring position at the end of the last queued action that writes it, and the end of the
 * last action whose target the walker cannot name (a 2D / memory-copy word, a flip).
 * An acquire waits for the exec thread only up to those two positions. */
#define SP_LBL_WORDS (0x10000u >> 2)
static u64 s_sp_lbl[SP_LBL_WORDS];
static u64 s_sp_lbl_any;
u32 gcm_label_base(void);   /* cellGcmSys.c: the label window's guest address */
static SP_A64 volatile LONG64 s_sp_w;     /* published write position (walker) */
static SP_A64 volatile LONG64 s_sp_r;     /* consumed position (exec thread) */
static SP_A64 volatile LONG   s_sp_bsleep; /* the exec thread is (about to be) asleep */
static SP_A64 volatile LONG   s_sp_await;  /* the walker waits for s_sp_r */
/* (track C) PS3_RSX_SPWAKE: the position the waiting walker needs s_sp_r to reach (written
 * before s_sp_await is raised); 0 = wake at every END as before */
static SP_A64 volatile LONG64 s_sp_await_tgt;
static int s_sp_wake_tgt = -1;

extern u32 g_rsx_dsp_tex_gen, g_rsx_dsp_misc_gen;
extern void (*g_rsx_dsp_limit_hook)(int what, u32 n);

static int sp_switch(void)
{
    static int on = -1;
    /* (next) default OFF: the critic measured it a net loss (semaphore stalls, sync points); =1 opts in.
     * (track C) PS3RECOMP_RSX_SPLIT wins when set; else PS3_RSX_SPLIT (rsx_tc.c's table). */
    if (on < 0) { const char* e = getenv("PS3RECOMP_RSX_SPLIT"); on = (e && *e) ? (*e != '0') : rsx_tc(TC_SPLIT); }
    return on;
}

static inline u64 sp_load_r(void) { return (u64)__atomic_load_n(&s_sp_r, __ATOMIC_ACQUIRE); }


/* ---- (rsx-par2) PS3_STALL_MS: the RSX side's threads -------------------------
 * Each thread that matters registers itself (rsx_diag_thread_here) and marks
 * its long waits (rsx_diag_wait). The stall thread then prints, per thread,
 * the marked wait and its age, the host RIP and the first return addresses on
 * its stack that fall in the exe's code (exe+offset, resolved offline with the
 * PDB). The target is suspended only for the register read and an 8 KB stack
 * copy: nothing that takes a lock or allocates runs while it is stopped. */
#ifdef _WIN32
static const char* const s_diag_name[RSX_DIAG_N] = { "walker", "rsx_exec", "rsx_vk_record" };
static struct { HANDLE h; DWORD tid; const char* volatile what; volatile ULONGLONG since; } s_diag[RSX_DIAG_N];
static SP_TLS int t_diag_who = -1;
int (*g_rsx_diag_backend)(char* buf, int size);   /* rsx_split.h */

void rsx_diag_thread_here(int who)
{
    if (who < 0 || who >= RSX_DIAG_N || s_diag[who].h) { if (who >= 0 && who < RSX_DIAG_N) t_diag_who = who; return; }
    HANDLE h = NULL;
    if (DuplicateHandle(GetCurrentProcess(), GetCurrentThread(), GetCurrentProcess(), &h,
                        THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, 0)) {
        s_diag[who].tid = GetCurrentThreadId();
        __atomic_store_n(&s_diag[who].h, h, __ATOMIC_RELEASE);
    }
    t_diag_who = who;
}
void rsx_diag_wait(const char* what)
{
    const int who = t_diag_who;
    if (who < 0) return;
    if (what) s_diag[who].since = GetTickCount64();
    __atomic_store_n(&s_diag[who].what, what, __ATOMIC_RELEASE);
}

static uintptr_t s_exe_lo, s_exe_hi, s_exe_base;
static void diag_exe_range(void)
{
    if (s_exe_hi) return;
    const u8* b = (const u8*)GetModuleHandleA(NULL);
    if (!b) return;
    const IMAGE_DOS_HEADER* d = (const IMAGE_DOS_HEADER*)(const void*)b;
    const IMAGE_NT_HEADERS* nt = (const IMAGE_NT_HEADERS*)(const void*)(b + d->e_lfanew);
    const IMAGE_SECTION_HEADER* sh = IMAGE_FIRST_SECTION(nt);
    uintptr_t lo = ~(uintptr_t)0, hi = 0;
    for (unsigned i = 0; i < nt->FileHeader.NumberOfSections; i++)
        if (sh[i].Characteristics & IMAGE_SCN_MEM_EXECUTE) {
            const uintptr_t a = (uintptr_t)b + sh[i].VirtualAddress;
            if (a < lo) lo = a;
            if (a + sh[i].Misc.VirtualSize > hi) hi = a + sh[i].Misc.VirtualSize;
        }
    s_exe_base = (uintptr_t)b; s_exe_lo = lo; s_exe_hi = hi;
}
static int diag_addr(char* buf, int size, uintptr_t a)
{
    if (a >= s_exe_lo && a < s_exe_hi) return snprintf(buf, (size_t)size, "exe+%llX", (unsigned long long)(a - s_exe_base));
    HMODULE m = NULL; char nm[64] = "?";
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           (LPCSTR)a, &m) && m) {
        char path[MAX_PATH];
        if (GetModuleFileNameA(m, path, sizeof path)) { const char* s = strrchr(path, '\\'); snprintf(nm, sizeof nm, "%s", s ? s + 1 : path); }
    }
    return snprintf(buf, (size_t)size, "%s+%llX", nm, (unsigned long long)(a - (uintptr_t)m));
}

int rsx_stall_snapshot(char* buf, int size)
{
    if (size < 256) return 0;
    diag_exe_range();
    static uint64_t stk[1024];
    int k = snprintf(buf, (size_t)size, "split: %s owner=%d wl=%llu pub=%llu w=%llu r=%llu rc=%llu label_pos=%llu bsleep=%ld await=%ld;",
                     s_sp.inited ? "on" : "off", s_sp.owner, (unsigned long long)s_sp.wl, (unsigned long long)s_sp.pub,
                     (unsigned long long)s_sp_w, (unsigned long long)s_sp_r, (unsigned long long)s_sp.rc,
                     (unsigned long long)s_sp.label_pos, (long)s_sp_bsleep, (long)s_sp_await);
    if (g_rsx_diag_backend && k < size - 200) k += g_rsx_diag_backend(buf + k, size - k - 100);
    const ULONGLONG now = GetTickCount64();
    for (int who = 0; who < RSX_DIAG_N && k < size - 200; who++) {
        HANDLE h = __atomic_load_n(&s_diag[who].h, __ATOMIC_ACQUIRE);
        if (!h) continue;
        const char* what = __atomic_load_n(&s_diag[who].what, __ATOMIC_ACQUIRE);
        k += snprintf(buf + k, (size_t)(size - k), " %s(tid %lu): wait=%s", s_diag_name[who], (unsigned long)s_diag[who].tid,
                      what ? what : "-");
        if (what) k += snprintf(buf + k, (size_t)(size - k), " for %llu ms", (unsigned long long)(now - s_diag[who].since));
        if (s_diag[who].tid == GetCurrentThreadId()) { k += snprintf(buf + k, (size_t)(size - k), ";"); continue; }
        CONTEXT c; memset(&c, 0, sizeof c);
        c.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
        SIZE_T got = 0;
        if (SuspendThread(h) == (DWORD)-1) { k += snprintf(buf + k, (size_t)(size - k), " (no suspend);"); continue; }
        const BOOL ok = GetThreadContext(h, &c);
        if (ok) ReadProcessMemory(GetCurrentProcess(), (LPCVOID)(uintptr_t)c.Rsp, stk, sizeof stk, &got);
        ResumeThread(h);
        if (!ok) { k += snprintf(buf + k, (size_t)(size - k), " (no context);"); continue; }
        k += snprintf(buf + k, (size_t)(size - k), " rip=");
        k += diag_addr(buf + k, size - k, (uintptr_t)c.Rip);
        k += snprintf(buf + k, (size_t)(size - k), " stack=");
        int n = 0;
        uintptr_t last = 0;
        for (size_t i = 0; i < got / 8 && n < 8 && k < size - 40; i++) {
            const uintptr_t a = (uintptr_t)stk[i];
            if (a < s_exe_lo || a >= s_exe_hi || a == last) continue;
            last = a;
            k += snprintf(buf + k, (size_t)(size - k), "%s", n ? "<" : "");
            k += diag_addr(buf + k, size - k, a);
            n++;
        }
        k += snprintf(buf + k, (size_t)(size - k), ";");
    }
    return k;
}
#else   /* Linux: the stall snapshot reads other threads' contexts -- Windows only */
int (*g_rsx_diag_backend)(char* buf, int size);
void rsx_diag_thread_here(int who) { (void)who; }
void rsx_diag_wait(const char* what) { (void)what; }
int  rsx_stall_snapshot(char* buf, int size) { (void)buf; (void)size; return 0; }
#endif

/* ---- the walker's side ------------------------------------------------- */

static void sp_publish(void)
{
    if (s_sp.pub == s_sp.wl) return;
    s_sp.pub = s_sp.wl;
    InterlockedExchange64(&s_sp_w, (LONG64)s_sp.wl);    /* full barrier: published before the flag is read */
    if (s_sp_bsleep) { s_sp.n_wake++; WakeByAddressSingle((PVOID)&s_sp_w); }
}

/* Until the exec thread has consumed everything before `target`. */
static void sp_wait_r(u64 target)
{
    u64 r = sp_load_r();
    if (r >= target) { s_sp.rc = r; return; }
    s_sp.n_wait++;
    const u64 t0 = __rdtsc(), spin = s_sp.ticks_us * 20u;
    rsx_diag_wait("sp_wait_r: the split ring (rsx_exec runs the queue)");
    for (;;) {
        r = sp_load_r();
        if (r >= target) break;
        if (__rdtsc() - t0 < spin) { _mm_pause(); continue; }
        if (s_sp_wake_tgt < 0) s_sp_wake_tgt = rsx_tc(TC_SPWAKE);
        InterlockedExchange64(&s_sp_await_tgt, s_sp_wake_tgt ? (LONG64)target : 0);
        InterlockedExchange(&s_sp_await, 1);
        r = sp_load_r();
        if (r < target) {
            LONG64 seen = (LONG64)r;
            WaitOnAddress((volatile VOID*)&s_sp_r, &seen, sizeof seen, 4);
        }
        InterlockedExchange(&s_sp_await, 0);
    }
    rsx_diag_wait(NULL);
    { const u64 dt = __rdtsc() - t0;
      s_sp.wait_ticks += dt;
      rsx_tc_count(TCC_WAIT_US, s_sp.ticks_us ? dt / s_sp.ticks_us : 0); }
    s_sp.rc = r;
}

/* Room for a record of `bytes` (header included): its header, size filled in. */
static u8* sp_alloc(u32 bytes)
{
    bytes = (bytes + 7u) & ~7u;
    u64 pos = s_sp.wl;
    const u32 off = (u32)(pos & (SP_RING - 1u));
    const u32 fill = off + bytes > SP_RING ? SP_RING - off : 0u;
    const u64 need = pos + fill + bytes;
    if (need - s_sp.rc > SP_RING) {
        s_sp.rc = sp_load_r();
        if (need - s_sp.rc > SP_RING) { s_sp.n_full++; sp_publish(); sp_wait_r(need - SP_RING); }
    }
    if (fill) {                                   /* the rest of the lap: skipped */
        sp_hdr* f = (sp_hdr*)(s_sp.ring + off);
        f->type = SP_WRAP; f->kind = 0; f->size = fill;
        pos += fill;
        s_sp.wl = pos;
    }
    sp_hdr* h = (sp_hdr*)(s_sp.ring + (pos & (SP_RING - 1u)));
    h->size = bytes;
    return (u8*)h;
}
static void sp_commit(const u8* rec)
{
    s_sp.wl += ((const sp_hdr*)rec)->size;
    s_sp.n_rec++;
    if (s_sp.wl - s_sp.pub >= SP_PUB) sp_publish();
}

static inline int sp_blk_same(const u8* a, const u8* b)
{
    u64 x[8], y[8];
    memcpy(x, a, 64); memcpy(y, b, 64);
    return !((x[0] ^ y[0]) | (x[1] ^ y[1]) | (x[2] ^ y[2]) | (x[3] ^ y[3]) |
             (x[4] ^ y[4]) | (x[5] ^ y[5]) | (x[6] ^ y[6]) | (x[7] ^ y[7]));
}

/* The blocks written since the last flush whose bytes the engine's instance
 * does not hold yet. */
static void sp_flush_state(void)
{
    u64 sum = s_sp_dirty[RSX_DSP_DIRTY_WORDS];
    if (!sum) return;
    s_sp_dirty[RSX_DSP_DIRTY_WORDS] = 0;
    u32 nd = 0;
    for (u64 m = sum; m; m &= m - 1u) nd += (u32)__builtin_popcountll(s_sp_dirty[__builtin_ctzll(m)]);
    sp_state* rec = (sp_state*)sp_alloc((u32)(sizeof(sp_state) + (size_t)nd * sizeof(sp_blk)));
    sp_blk* b = (sp_blk*)(rec + 1);
    const u8* cur = (const u8*)s_sp.a->regs;
    u32 n = 0;
    while (sum) {
        const u32 w = (u32)__builtin_ctzll(sum);
        sum &= sum - 1u;
        u64 m = s_sp_dirty[w];
        s_sp_dirty[w] = 0;
        while (m) {
            const u32 id = w * 64u + (u32)__builtin_ctzll(m);
            m &= m - 1u;
            if (id >= RSX_DSP_BLK_COUNT) continue;
            const u8* src = cur + (size_t)id * RSX_DSP_BLK_BYTES;
            u8* have = s_sp.sent + (size_t)id * RSX_DSP_BLK_BYTES;
            if (sp_blk_same(src, have)) { s_sp.n_same++; continue; }
            memcpy(have, src, RSX_DSP_BLK_BYTES);
            b[n].id = id; b[n].pad = 0;
            memcpy(b[n].b, src, RSX_DSP_BLK_BYTES);
            n++;
        }
    }
    if (!n) return;                               /* nothing changed: not committed */
    rec->h.type = SP_STATE; rec->h.kind = 0;
    rec->h.size = (u32)(sizeof(sp_state) + (size_t)n * sizeof(sp_blk));
    rec->n = n; rec->pad = 0;
    s_sp.n_blk += n;
    sp_commit((const u8*)rec);
}

static void sp_event(u32 kind, u32 a, u32 b, const u8* data, u32 bytes)
{
    sp_flush_state();
    sp_event_rec* e = (sp_event_rec*)sp_alloc((u32)sizeof(sp_event_rec) + bytes);
    e->h.type = SP_EVENT; e->h.kind = (u16)kind;
    e->a = a; e->b = b;
    const rsx_dispatch* r = s_sp.a;
    e->s.current_primitive = r->current_primitive;
    e->s.in_begin_end = (u32)r->in_begin_end;
    e->s.pair_packets = r->pair_packets;
    e->s.vp_gen = r->vp_gen;
    e->s.tgen = s_sp.tgen;
    e->s.mgen = s_sp.mgen;
    e->s.const_gen = r->const_gen; e->s.pad = g_rsx_tc_src;   /* (track C) the draw's source */
    /* (track C) PS3_RSX_DIGEST=check: the walker's state as the engine must see it at this END */
    e->dg = (kind == EV_END && rsx_tc_digest_mode() == 2) ? ((rsx_tc_state_hash(r) ^ rsx_tc_pair_hash(1)) | 1u) : 0u;
    if (bytes) memcpy(e + 1, data, bytes);
    sp_commit((const u8*)e);
    if (kind == EV_END || kind == EV_CLEAR || kind == EV_FLIP) sp_publish();   /* one draw's worth at a time */
}

/* The walker's instance's sinks: the engine's, as events. */
static void rec_clear(void* u, const rsx_dispatch* r, u32 mask) { (void)u; (void)r; sp_event(EV_CLEAR, mask, 0, NULL, 0); }
static void rec_begin(void* u, const rsx_dispatch* r, u32 prim) { (void)u; (void)r; rsx_tc_pair_reset(1); sp_event(EV_BEGIN, prim, 0, NULL, 0); }
static void rec_end(void* u, const rsx_dispatch* r) { (void)u; (void)r; sp_event(EV_END, 0, 0, NULL, 0); }
static void rec_arrays(void* u, const rsx_dispatch* r, u32 first, u32 count) { (void)u; (void)r; rsx_tc_pair_note(1, 1, first, count); sp_event(EV_ARRAYS, first, count, NULL, 0); }
static void rec_index(void* u, const rsx_dispatch* r, u32 first, u32 count) { (void)u; (void)r; rsx_tc_pair_note(1, 2, first, count); sp_event(EV_INDEX, first, count, NULL, 0); }
static void rec_inline(void* u, const rsx_dispatch* r, const u8* data, u32 bytes)
{
    (void)u; (void)r;
    if (bytes > RSX_DSP_INLINE_MAX_BYTES) bytes = RSX_DSP_INLINE_MAX_BYTES;   /* cannot happen: the dispatcher's cap */
    rsx_tc_pair_note(1, 3, bytes, 0);
    sp_event(EV_INLINE, bytes, 0, data, bytes);
}
static void rec_flip(void* u, const rsx_dispatch* r, u32 arg) { (void)u; (void)r; sp_event(EV_FLIP, arg, 0, NULL, 0); }
static void rec_limit(int what, u32 n)
{
    sp_act_rec* a = (sp_act_rec*)sp_alloc((u32)sizeof(sp_act_rec));
    a->h.type = SP_LIMIT; a->h.kind = 0;
    a->a = (u32)what; a->b = n; a->c = 0; a->pad = 0;
    sp_commit((const u8*)a);
}

/* ---- the exec thread ---------------------------------------------------- */

static void sp_exec(const u8* p, rsx_dispatch* e)
{
    const sp_hdr* h = (const sp_hdr*)p;
    switch (h->type) {
    case SP_WRAP: break;
    case SP_STATE: {
        const sp_state* r = (const sp_state*)p;
        const sp_blk* b = (const sp_blk*)(r + 1);
        u8* base = (u8*)e->regs;
        u64* const d = e->dirty;   /* (rnd1) PS3RECOMP_ENG_DELTA: the engine's instance tracks them too */
        for (u32 i = 0; i < r->n; i++) {
            const u32 id = b[i].id;
            memcpy(base + (size_t)id * RSX_DSP_BLK_BYTES, b[i].b, RSX_DSP_BLK_BYTES);
            if (d) { d[id >> 6] |= 1ull << (id & 63u); d[RSX_DSP_DIRTY_WORDS] |= 1ull << (id >> 6); }
        }
        break; }
    case SP_EVENT: {
        const sp_event_rec* r = (const sp_event_rec*)p;
        e->current_primitive = r->s.current_primitive;
        e->in_begin_end = (int)r->s.in_begin_end;
        e->pair_packets = r->s.pair_packets;
        e->vp_gen = r->s.vp_gen;
        e->const_gen = r->s.const_gen;   /* the walker's instance bumped it (constants arrive as blocks) */
        g_rsx_dsp_tex_gen = r->s.tgen;
        g_rsx_dsp_misc_gen = r->s.mgen;
        const rsx_dispatch_sink* k = &e->sink;
        switch (h->kind) {
        case EV_CLEAR:  if (k->clear) k->clear(k->user, e, r->a); break;
        case EV_BEGIN:  if (k->begin) k->begin(k->user, e, r->a); break;
        case EV_END:    g_rsx_tc_ref = r->dg; g_rsx_tc_src_exec = r->s.pad; if (k->end) k->end(k->user, e);
                        g_rsx_tc_ref = 0; g_rsx_tc_src_exec = ~0u; break;
        case EV_ARRAYS: if (k->draw_arrays) k->draw_arrays(k->user, e, r->a, r->b); break;
        case EV_INDEX:  if (k->draw_index_array) k->draw_index_array(k->user, e, r->a, r->b); break;
        case EV_INLINE: {
            /* where the dispatcher keeps it: the engine's sink holds the pointer until END */
            const u32 n = r->a <= RSX_DSP_INLINE_MAX_BYTES ? r->a : RSX_DSP_INLINE_MAX_BYTES;
            memcpy(e->inline_data, r + 1, n);
            if (k->inline_array) k->inline_array(k->user, e, e->inline_data, n);
            break; }
        case EV_FLIP:   if (k->flip) k->flip(k->user, e, r->a); break;
        default: break;
        }
        break; }
    case SP_ACT: {
        const sp_act_rec* r = (const sp_act_rec*)p;
        gcm_split_run(h->kind, r->a, r->b, r->c);
        break; }
    case SP_LIMIT: {
        const sp_act_rec* r = (const sp_act_rec*)p;
        if (g_rsx_dsp_limit_hook) g_rsx_dsp_limit_hook((int)r->a, r->b);
        break; }
    default: break;
    }
}

/* (Dead Souls) PS3_RSX_CAP / PS3_RSX_REPLAY, below */
static int cap_on_(void);
static void cap_after(const u8* p, const rsx_dispatch* e);
static void cap_exec_idle(void);
static void cap_init(void);

static DWORD WINAPI sp_exec_thread(LPVOID arg)
{
    (void)arg;
    /* the draw engine's thread: the RSX role (PS3_CPU_PLACE / PS3_HIGHQOS / PS3_PLACE_PRIO) */
    ps3_host_place_self_once(PS3_PLACE_RSX);
    rsx_diag_thread_here(RSX_DIAG_EXEC);       /* (rsx-par2) PS3_STALL_MS sees this thread */
    rsx_dispatch* e = rsx_draw_engine_dsp();
    /* the walker writes s_sp all the time: what this thread needs of it, once */
    const u8* const ring = s_sp.ring;
    u64 r = (u64)s_sp_r;
    const u64 spin = s_sp.ticks_us * 30u;
    s_sp_wake_tgt = rsx_tc(TC_SPWAKE);
    const int cap_on = cap_on_();
    for (;;) {
        u64 w = (u64)__atomic_load_n(&s_sp_w, __ATOMIC_ACQUIRE);
        if (w == r) {                             /* idle: spin a little, then sleep until published */
            const u64 t0 = __rdtsc();
            while (w == r && __rdtsc() - t0 < spin) {
                _mm_pause();
                w = (u64)__atomic_load_n(&s_sp_w, __ATOMIC_ACQUIRE);
            }
            if (w == r) {
                rsx_diag_wait("idle: no records");
                InterlockedExchange(&s_sp_bsleep, 1);
                w = (u64)__atomic_load_n(&s_sp_w, __ATOMIC_ACQUIRE);
                if (w == r) {
                    LONG64 seen = (LONG64)r;
                    WaitOnAddress((volatile VOID*)&s_sp_w, &seen, sizeof seen, 100);
                }
                InterlockedExchange(&s_sp_bsleep, 0);
                rsx_diag_wait(NULL);
                continue;
            }
        }
        while (r != w) {
            const u8* p = ring + (r & (SP_RING - 1u));
            const sp_hdr h = *(const sp_hdr*)p;
            sp_exec(p, e);
            r += h.size;
            if (cap_on) cap_after(p, e);
            if (h.type == SP_EVENT && h.kind == EV_END) {   /* a draw done: the walker may be waiting on it */
                if (s_sp_wake_tgt > 0) {
                    /* (track C) PS3_RSX_SPWAKE: a full barrier (the walker raises s_sp_await, then
                     * re-reads s_sp_r), and a wake only when its wait is over */
                    InterlockedExchange64(&s_sp_r, (LONG64)r);
                    if (s_sp_await && (u64)__atomic_load_n(&s_sp_await_tgt, __ATOMIC_ACQUIRE) <= r) {
                        rsx_tc_count(TCC_WAKES, 1);
                        WakeByAddressSingle((PVOID)&s_sp_r);
                    }
                } else {
                    __atomic_store_n(&s_sp_r, (LONG64)r, __ATOMIC_RELEASE);
                    if (s_sp_await) { rsx_tc_count(TCC_WAKES, 1); WakeByAddressSingle((PVOID)&s_sp_r); }
                }
            }
        }
        cap_exec_idle();
        InterlockedExchange64(&s_sp_r, (LONG64)r);   /* full barrier: before the walker's flag is read */
        if (s_sp_await) { rsx_tc_count(TCC_WAKES, 1); WakeByAddressSingle((PVOID)&s_sp_r); }
    }
    return 0;
}

/* ---- ownership ---------------------------------------------------------- */

/* dst's whole dispatcher state from src, keeping dst's own sinks and hooks */
static void sp_copy_state(rsx_dispatch* dst, const rsx_dispatch* src)
{
    const rsx_dispatch_sink sk = dst->sink;
    u64* const d = dst->dirty;
    u32* const tg = dst->tgen;
    u32* const mg = dst->mgen;
    void (*const lh)(int, u32) = dst->limit_hook;
    memcpy(dst, src, sizeof *dst);
    dst->sink = sk; dst->dirty = d; dst->tgen = tg; dst->mgen = mg; dst->limit_hook = lh;
}

/* the engine's instance -> the walker's (the exec thread is idle) */
static void sp_take(void)
{
    const rsx_dispatch* e = rsx_draw_engine_dsp();
    sp_copy_state(s_sp.a, e);
    memcpy(s_sp.sent, e->regs, (size_t)RSX_DSP_BLK_COUNT * RSX_DSP_BLK_BYTES);
    memset(s_sp_dirty, 0, sizeof s_sp_dirty);
    /* past every value the engine has cached: its first split draw re-derives */
    s_sp.tgen = g_rsx_dsp_tex_gen + 1u;
    s_sp.mgen = g_rsx_dsp_misc_gen + 1u;
    s_sp.owner = 1;
}

/* the walker's instance -> the engine's (everything queued has run) */
static void sp_give(void)
{
    rsx_dispatch* e = rsx_draw_engine_dsp();
    sp_copy_state(e, s_sp.a);
    if (e->dirty) {   /* (rnd1) PS3RECOMP_ENG_DELTA: every block may have changed */
        for (u32 w = 0; w < RSX_DSP_DIRTY_WORDS; w++) e->dirty[w] = ~0ull;
        e->dirty[RSX_DSP_DIRTY_WORDS] = (1ull << RSX_DSP_DIRTY_WORDS) - 1u;
    }
    g_rsx_dsp_tex_gen = s_sp.tgen + 1u;
    g_rsx_dsp_misc_gen = s_sp.mgen + 1u;
    s_sp.owner = 0;
}

static int sp_init(void)
{
    s_sp.a = (rsx_dispatch*)calloc(1, sizeof(rsx_dispatch));
    s_sp.sent = (u8*)malloc((size_t)RSX_DSP_BLK_COUNT * RSX_DSP_BLK_BYTES);
    s_sp.ring = (u8*)VirtualAlloc(NULL, SP_RING, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!s_sp.a || !s_sp.sent || !s_sp.ring) goto fail;
    {   /* the walker's instance: the engine's sinks as events (only those the engine has) */
        const rsx_dispatch* e = rsx_draw_engine_dsp();
        rsx_dispatch_sink sk;
        memset(&sk, 0, sizeof sk);
        if (e->sink.clear)            sk.clear = rec_clear;
        if (e->sink.begin)            sk.begin = rec_begin;
        if (e->sink.end)              sk.end = rec_end;
        if (e->sink.draw_arrays)      sk.draw_arrays = rec_arrays;
        if (e->sink.draw_index_array) sk.draw_index_array = rec_index;
        if (e->sink.inline_array)     sk.inline_array = rec_inline;
        if (e->sink.flip)             sk.flip = rec_flip;
        rsx_dispatch_init(s_sp.a, &sk);
        s_sp.a->dirty = s_sp_dirty;
        s_sp.a->tgen = &s_sp.tgen;
        s_sp.a->mgen = &s_sp.mgen;
        s_sp.a->limit_hook = rec_limit;
    }
    {   /* rdtsc ticks per microsecond, over 2 ms */
        LARGE_INTEGER f, a, b;
        QueryPerformanceFrequency(&f); QueryPerformanceCounter(&a);
        const u64 c0 = __rdtsc();
        do { QueryPerformanceCounter(&b); } while ((b.QuadPart - a.QuadPart) * 500 < f.QuadPart);
        const double us = (double)(b.QuadPart - a.QuadPart) * 1e6 / (double)f.QuadPart;
        s_sp.ticks_us = (u64)((double)(__rdtsc() - c0) / us);
        if (!s_sp.ticks_us) s_sp.ticks_us = 3000;
    }
    s_sp_w = s_sp_r = 0;
    s_sp.wl = s_sp.rc = s_sp.pub = s_sp.label_pos = 0;
    cap_init();   /* (Dead Souls) PS3_RSX_CAP: before the exec thread reads it */
    s_sp.thread = CreateThread(NULL, 0, sp_exec_thread, NULL, 0, NULL);
    if (!s_sp.thread) goto fail;
    SetThreadPriority(s_sp.thread, GetThreadPriority(GetCurrentThread()));
#ifdef _WIN32
    { typedef HRESULT (WINAPI *set_desc_fn)(HANDLE, PCWSTR);
      set_desc_fn sd = (set_desc_fn)(void*)GetProcAddress(GetModuleHandleA("kernel32.dll"), "SetThreadDescription");
      if (sd) sd(s_sp.thread, L"rsx_exec"); }
#endif
    s_sp.inited = 1;
    fprintf(stderr, "[rsx split] draw engine on its own thread (hosttid %lu), FIFO walker + dispatch on hosttid %lu, %u MB ring "
                    "(PS3RECOMP_RSX_SPLIT=0 = one thread)\n",
            SP_THREAD_ID(s_sp.thread), (unsigned long)GetCurrentThreadId(), SP_RING >> 20);
    return 1;
fail:
    fprintf(stderr, "[rsx split] could not start (memory or thread): one thread, as before\n");
    free(s_sp.a); free(s_sp.sent);
    if (s_sp.ring) VirtualFree(s_sp.ring, 0, MEM_RELEASE);
    s_sp.a = NULL; s_sp.sent = NULL; s_sp.ring = NULL;
    s_sp.failed = 1;
    return 0;
}

/* PS3RECOMP_RSX_SPLIT_STATS=1: every ~5 s, the walker's side of the ring. */
static void sp_stats(void)
{
    static int on = -1;
    if (on < 0) on = getenv("PS3RECOMP_RSX_SPLIT_STATS") ? 1 : 0;
    if (!on) return;
    const unsigned long long now = GetTickCount64();
    if (!s_sp.t_report) { s_sp.t_report = now; return; }
    if (now - s_sp.t_report < 5000) return;
    const double sec = (double)(now - s_sp.t_report) / 1000.0;
    static u64 wl0;
    fprintf(stderr, "[rsx split] per s: %.0f drains, %.0f records, %.1f MB, %.0f blocks sent (%.0f unchanged), "
                    "walker waits %.0f (%.2f ms), ring full %.0f, wakes %.0f\n",
            s_sp.n_drain / sec, s_sp.n_rec / sec, (double)(s_sp.wl - wl0) / 1e6 / sec, s_sp.n_blk / sec, s_sp.n_same / sec,
            s_sp.n_wait / sec, (double)s_sp.wait_ticks / (double)s_sp.ticks_us / 1000.0 / sec,
            s_sp.n_full / sec, s_sp.n_wake / sec);
    s_sp.n_drain = s_sp.n_rec = s_sp.n_blk = s_sp.n_same = s_sp.n_wait = s_sp.wait_ticks = s_sp.n_full = s_sp.n_wake = 0;
    s_sp.t_report = now;
    wl0 = s_sp.wl;
}

/* ---- the walker's API ---------------------------------------------------- */

int rsx_split_drain_begin(void)
{
    if (!sp_switch() || s_sp.failed || !rsx_draw_engine_ready()) { rsx_split_release(); return 0; }
    if (!s_sp.inited && !sp_init()) return 0;
    if (!s_sp.owner) sp_take();
    s_sp.n_drain++;
    sp_stats();
    return 1;
}

void rsx_split_release(void)
{
    if (!s_sp.owner) return;
    rsx_split_sync();
    sp_give();
}

void rsx_split_burst(u32 method, int incr, const u32* be_words, u32 count)
{
    rsx_dispatch_burst(s_sp.a, method & 0x1FFCu, incr, be_words, count);
}

/* (Dead Souls, PC port) one draw run straight to the walker's sinks: what VB_INDEX_BATCH / VB_VERTEX_BATCH
 * words do (rsx_dispatch.c), without the 256-element limit of a word */
void rsx_split_draw_run(int indexed, u32 first, u32 count)
{
    rsx_dispatch* a = s_sp.a;
    a->pair_packets++;
    if (indexed) { if (a->sink.draw_index_array) a->sink.draw_index_array(a->sink.user, a, first, count); }
    else if (a->sink.draw_arrays) a->sink.draw_arrays(a->sink.user, a, first, count);
}

void rsx_split_method(u32 method, u32 arg)
{
    /* as rsx_draw_engine_method masks it */
    const u32 m = (method >= 0xE000u) ? (method & 0xFFFCu) : (method & 0x1FFCu);
    rsx_dispatch_method(s_sp.a, m, arg);
}

/* (track C) PS3_RSX_LBLWAIT: which label an action writes (gcm_split_run's cases) */
static void sp_lbl_note(u32 kind, u32 a)
{
    const u64 end = s_sp.wl;
    const u32 base = gcm_label_base();
    u32 la;
    if (kind == RSX_SPLIT_ACT_SEMA) la = a;                         /* NV406E release: a = the label */
    else if (kind == RSX_SPLIT_ACT_WORD) {
        const u32 subch = a >> 13, m = a & 0x1FFCu;
        if (a == 0xEB00u || a == 0xEB04u || a == 0xE920u || a == 0xE924u || (subch == 7 && m == 0x0B00u)) return;
        if (subch > 1) { s_sp_lbl_any = end; return; }              /* the 2D / memory-copy engines: anywhere */
        if (m != 0x1D70u && m != 0x1D74u) return;                   /* SET_REFERENCE, reports, 0x1D6C: no label */
        /* the back-end / texture-read release (rsx_commands.c): base + (SEMAPHORE_OFFSET & 0xFFFFFF);
         * the walker's instance holds the offset the exec thread will have by then (same order) */
        la = base + (s_sp.a->regs[0x1D6Cu >> 2] & 0x00FFFFFFu);
    } else { s_sp_lbl_any = end; return; }                          /* a flip: say anything */
    const u32 off = la - base;
    if (off < 0x10000u) s_sp_lbl[off >> 2] = end;
    else s_sp_lbl_any = end;
}

void rsx_split_act(u32 kind, u32 a, u32 b, u32 c)
{
    sp_flush_state();                 /* the engine's state is the walker's when the action runs */
    sp_act_rec* r = (sp_act_rec*)sp_alloc((u32)sizeof(sp_act_rec));
    r->h.type = SP_ACT; r->h.kind = (u16)kind;
    r->a = a; r->b = b; r->c = c; r->pad = 0;
    sp_commit((const u8*)r);
    s_sp.label_pos = s_sp.wl;
    sp_lbl_note(kind, a);
}

void rsx_split_wait_labels(void)
{
    if (s_sp.rc >= s_sp.label_pos) return;
    sp_publish();
    sp_wait_r(s_sp.label_pos);
}

/* (track C) before the walker reads label `la` for a semaphore acquire */
void rsx_split_wait_label(u32 la)
{
    rsx_tc_count(TCC_ACQ, 1);
    if (!rsx_tc(TC_LBLWAIT)) {
        if (s_sp.rc >= s_sp.label_pos) return;
        rsx_tc_count(TCC_ACQ_WAIT, 1);
        sp_publish();
        sp_wait_r(s_sp.label_pos);
        return;
    }
    const u32 off = la - gcm_label_base();
    u64 need = s_sp_lbl_any;
    if (off < 0x10000u) { const u64 p = s_sp_lbl[off >> 2]; if (p > need) need = p; }
    else need = s_sp.label_pos;
    if (s_sp.rc < need) s_sp.rc = sp_load_r();
    if (s_sp.rc >= need) {
        if (s_sp.rc < s_sp.label_pos) rsx_tc_count(TCC_ACQ_SKIP, 1);   /* the old rule would have waited */
        return;
    }
    rsx_tc_count(TCC_ACQ_WAIT, 1);
    sp_publish();
    sp_wait_r(need);
}

/* (track C) PS3_RSX_WALKON: has the exec thread run everything queued? */
int rsx_split_idle(void)
{
    if (!s_sp.inited) return 1;
    if (s_sp.rc >= s_sp.wl) return 1;
    s_sp.rc = sp_load_r();
    return s_sp.rc >= s_sp.wl;
}
/* ...and publish what is queued, so it does (the walker is about to poll). */
void rsx_split_publish(void) { if (s_sp.inited) { sp_flush_state(); sp_publish(); } }

void rsx_split_sync(void)
{
    if (!s_sp.inited) return;
    rsx_tc_count(TCC_SYNC, 1);
    sp_flush_state();
    sp_publish();
    sp_wait_r(s_sp.wl);
}


/* ---- (Dead Souls 2026-12-19) PS3_RSX_CAP / PS3_RSX_REPLAY: one frame, recorded and drawn again -----
 *
 * Capture (PS3_RSX_CAP=<dir>, on the exec thread): everything the draw engine consumes for a frame is
 * this ring's records, so a frame is (a) the engine's dispatcher state at its start (regs / vp /
 * constants and the scalars), (b) its records, flip to flip, and (c) the guest memory the RSX can read
 * at its end (local memory and every IO-mapped range) plus the gcm state (IO map, display buffers,
 * tiles). Whenever a frame has more draws than PS3_RSX_CAP_MIN (default 1500) and 15% more than the
 * best one so far (at most once every PS3_RSX_CAP_GAP s, default 20), it is written to
 * <dir>/cap_<k>/ (k rotates over PS3_RSX_CAP_KEEP, default 3): frame.bin, mem.bin and live.ppm (the
 * presented image). PS3_RSX_CAP_AFTER=<flips>: none before. Each capture stalls the game for the memory write (~0.5 GB).
 *
 * Replay (PS3_RSX_REPLAY=<dir>/cap_<k>, on the frame clock thread, from inside the FIFO drain once the
 * game has flipped PS3_RSX_REPLAY_AFTER times, default 600): the game is left waiting, and the frame
 * is pushed through the ring PS3_RSX_REPLAY_N times (default 20) -- memory and the start state put back
 * before each, the generation counters moved on as a new frame's would be -- then presented. Per
 * iteration: the exec thread's wall and CPU time, the present, the process CPU. The last present goes
 * to <dir>/replay.ppm. Then the process exits. */
#ifndef _WIN32
#include <sys/uio.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>
#include <time.h>
#endif
u32 cellGcm_flip_request_count(void);
size_t gcm_cap_state_size(void);
void gcm_cap_state_save(void* out);
int gcm_cap_state_load(const void* in);
int gcm_cap_regions(u32* ea, u32* size, int max);
size_t gcm_cap_2d_size(void);
void gcm_cap_2d_save(void* out);
void gcm_cap_2d_load(const void* in);
void rsx_vulkan_backend_dump_next(const char* path);
void rsx_vulkan_backend_present(void);
u32 rsx_draw_engine_last_flip_buffer(void);
void rsx_draw_engine_set_last_flip_buffer(u32 id);
int rsx_draw_engine_cap_write_back_all(void);
void rsx_draw_engine_drop_surfaces(void);
extern uint8_t* vm_base;

#define CAP_MAGIC 0x43525344u   /* "DSRC" */
#define CAP_VER   3u
#define CAP_STATE_BYTES ((size_t)RSX_DSP_BLK_COUNT * RSX_DSP_BLK_BYTES)
typedef struct { u32 current_primitive, in_begin_end, pair_packets, vp_gen, const_gen, tgen, mgen, flip_buffer; } cap_scal;
typedef struct { u32 magic, ver, draws, nregions; u64 rec_bytes, state_bytes, gcm_bytes, mem_bytes; } cap_hdr;

static struct {
    int on;
    const char* dir;
    u32 min_draws, gap_s, keep, written, after;
    u8* start;          /* the engine's regs/vp/constants at the frame's start */
    u8* g2d;            /* the 2D engines' registers then */
    cap_scal sc;
    u8* buf; size_t len, cap;
    u32 draws, best, overflow;
    unsigned long long last_ms;
    u32 boundaries;
} s_cap;
static volatile LONG64 s_sp_exec_cpu_ns;   /* the exec thread's CPU time, as of its last idle (replay) */
static int s_replay_on;

static unsigned long long cap_now_ms(void)
{
#ifdef _WIN32
    return GetTickCount64();
#else
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (unsigned long long)t.tv_sec * 1000ull + (unsigned long long)t.tv_nsec / 1000000ull;
#endif
}
static u64 cap_thread_cpu_ns(void)
{
#ifdef _WIN32
    FILETIME a, b, k, u; GetThreadTimes(GetCurrentThread(), &a, &b, &k, &u);
    return ((((u64)k.dwHighDateTime << 32) | k.dwLowDateTime) + (((u64)u.dwHighDateTime << 32) | u.dwLowDateTime)) * 100u;
#else
    struct timespec t; clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t); return (u64)t.tv_sec * 1000000000ull + (u64)t.tv_nsec;
#endif
}
static u64 cap_process_cpu_ns(void)
{
#ifdef _WIN32
    FILETIME a, b, k, u; GetProcessTimes(GetCurrentProcess(), &a, &b, &k, &u);
    return ((((u64)k.dwHighDateTime << 32) | k.dwLowDateTime) + (((u64)u.dwHighDateTime << 32) | u.dwLowDateTime)) * 100u;
#else
    struct rusage r; getrusage(RUSAGE_SELF, &r);
    return ((u64)r.ru_utime.tv_sec + (u64)r.ru_stime.tv_sec) * 1000000000ull + ((u64)r.ru_utime.tv_usec + (u64)r.ru_stime.tv_usec) * 1000ull;
#endif
}
static u64 cap_wall_ns(void)
{
#ifdef _WIN32
    LARGE_INTEGER f, c; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&c);
    return (u64)((double)c.QuadPart * 1e9 / (double)f.QuadPart);
#else
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (u64)t.tv_sec * 1000000000ull + (u64)t.tv_nsec;
#endif
}

/* `n` bytes of guest memory at `ea` into `out`; pages the process cannot read come back as zeros.
 * Returns the bytes that could not be read. */
static size_t cap_read_guest(u8* out, u32 ea, size_t n)
{
    size_t bad = 0;
    for (size_t o = 0; o < n; o += 1u << 16) {
        const size_t c = n - o < (1u << 16) ? n - o : (1u << 16);
        const u8* src = vm_base + (size_t)ea + o;
#ifdef _WIN32
        MEMORY_BASIC_INFORMATION mi;
        if (VirtualQuery(src, &mi, sizeof mi) && mi.State == MEM_COMMIT && !(mi.Protect & (PAGE_NOACCESS | PAGE_GUARD))) memcpy(out + o, src, c);
        else { memset(out + o, 0, c); bad += c; }
#else
        struct iovec l = { out + o, c }, r = { (void*)src, c };
        if (process_vm_readv(getpid(), &l, 1, &r, 1, 0) != (ssize_t)c) { memset(out + o, 0, c); bad += c; }
#endif
    }
    return bad;
}

static void cap_frame_start(const rsx_dispatch* e)
{
    memcpy(s_cap.start, e->regs, CAP_STATE_BYTES);
    s_cap.sc.current_primitive = e->current_primitive; s_cap.sc.in_begin_end = (u32)e->in_begin_end;
    s_cap.sc.pair_packets = e->pair_packets; s_cap.sc.vp_gen = e->vp_gen; s_cap.sc.const_gen = e->const_gen;
    s_cap.sc.tgen = g_rsx_dsp_tex_gen; s_cap.sc.mgen = g_rsx_dsp_misc_gen; s_cap.sc.flip_buffer = 0;
    gcm_cap_2d_save(s_cap.g2d);
    s_cap.len = 0; s_cap.draws = 0; s_cap.overflow = 0;
}

static void cap_write(void)
{
    char d[1024], f[1100], t[1100];
    const u32 k = s_cap.written % s_cap.keep;
    snprintf(d, sizeof d, "%s/cap_%u", s_cap.dir, k);
#ifdef _WIN32
    CreateDirectoryA(s_cap.dir, NULL); CreateDirectoryA(d, NULL);
#else
    mkdir(s_cap.dir, 0755); mkdir(d, 0755);
#endif
    const u64 t0 = cap_wall_ns();
    /* NOT by default: writing every tracked target back into guest memory overwrote live game data (a stale
     * target over memory the title had reused: vertex buffers -> the yellow ground, 2026-12-19). PS3_RSX_CAP_WB=1 */
    static int wbon = -1; if (wbon < 0) { const char* e = getenv("PS3_RSX_CAP_WB"); wbon = e && *e == '1'; }
    const int wb = wbon ? rsx_draw_engine_cap_write_back_all() : 0;
    u32 ea[64], sz[64];
    const int nr = gcm_cap_regions(ea, sz, 64);
    const size_t gb = gcm_cap_state_size() + gcm_cap_2d_size();
    u8* g = (u8*)malloc(gb);
    if (!g) return;
    gcm_cap_state_save(g);
    memcpy(g + gcm_cap_state_size(), s_cap.g2d, gcm_cap_2d_size());   /* the 2D registers as the frame started */
    cap_hdr h; memset(&h, 0, sizeof h);
    h.magic = CAP_MAGIC; h.ver = CAP_VER; h.draws = s_cap.draws; h.nregions = (u32)nr;
    h.rec_bytes = s_cap.len; h.state_bytes = CAP_STATE_BYTES + sizeof(cap_scal); h.gcm_bytes = gb;
    for (int i = 0; i < nr; i++) h.mem_bytes += sz[i];
    /* the memory first: what the frame read is still there (the guest cannot move on while this thread holds the frame) */
    snprintf(f, sizeof f, "%s/mem.bin", d); snprintf(t, sizeof t, "%s.tmp", f);
    FILE* m = fopen(t, "wb");
    size_t bad = 0;
    if (m) {
        fwrite(ea, sizeof(u32), (size_t)nr, m); fwrite(sz, sizeof(u32), (size_t)nr, m);
        u8* chunk = (u8*)malloc(4u << 20);
        for (int i = 0; chunk && i < nr; i++)
            for (size_t o = 0; o < sz[i]; o += 4u << 20) {
                const size_t c = sz[i] - o < (4u << 20) ? sz[i] - o : (4u << 20);
                bad += cap_read_guest(chunk, ea[i] + (u32)o, c);
                fwrite(chunk, 1, c, m);
            }
        free(chunk);
        fclose(m); remove(f); rename(t, f);
    }
    snprintf(f, sizeof f, "%s/frame.bin", d); snprintf(t, sizeof t, "%s.tmp", f);
    FILE* o = fopen(t, "wb");
    if (o) {
        fwrite(&h, sizeof h, 1, o);
        s_cap.sc.flip_buffer = rsx_draw_engine_last_flip_buffer();   /* the one this frame's present shows */
        fwrite(s_cap.start, 1, CAP_STATE_BYTES, o); fwrite(&s_cap.sc, sizeof s_cap.sc, 1, o);
        fwrite(g, 1, gb, o);
        fwrite(s_cap.buf, 1, s_cap.len, o);
        fclose(o); remove(f); rename(t, f);
    }
    free(g);
    /* the frame as it stands at its flip: presented from here (the frame clock is inside the drain) */
    snprintf(f, sizeof f, "%s/live.ppm", d);
    rsx_vulkan_backend_dump_next(f);
    if (g_rsx_drain_end_hook) g_rsx_drain_end_hook();   /* the recording worker done, as at a drain's end */
    rsx_vulkan_backend_present();
    s_cap.written++;
    fprintf(stderr, "[rsx-cap] frame with %u draws -> %s: %d targets written back, %.1f MB of records, %d ranges / %.0f MB of memory (%zu bytes unreadable), %.0f ms\n",
            s_cap.draws, d, wb, (double)s_cap.len / 1e6, nr, (double)h.mem_bytes / 1e6, bad, (double)(cap_wall_ns() - t0) / 1e6);
    for (int i = 0; i < nr; i++) fprintf(stderr, "[rsx-cap]   range %08X + %08X\n", ea[i], sz[i]);
}

/* after the exec thread ran one record */
static void cap_after(const u8* p, const rsx_dispatch* e)
{
    const sp_hdr* h = (const sp_hdr*)p;
    if (h->type == SP_WRAP) return;
    if (!s_cap.start) {   /* first call: the buffers, and this frame is not whole */
        s_cap.start = (u8*)malloc(CAP_STATE_BYTES);
        s_cap.g2d = (u8*)malloc(gcm_cap_2d_size());
        if (!s_cap.g2d) { s_cap.on = 0; return; }
        s_cap.cap = 64u << 20; s_cap.buf = (u8*)malloc(s_cap.cap);
        if (!s_cap.start || !s_cap.buf) { s_cap.on = 0; return; }
        s_cap.overflow = 1;
        return;
    }
    if (s_cap.len + h->size > s_cap.cap) {
        if (s_cap.cap < (512u << 20)) {
            u8* nb = (u8*)realloc(s_cap.buf, s_cap.cap * 2u);
            if (nb) { s_cap.buf = nb; s_cap.cap *= 2u; }
        }
        if (s_cap.len + h->size > s_cap.cap) s_cap.overflow = 1;
    }
    if (!s_cap.overflow) { memcpy(s_cap.buf + s_cap.len, p, h->size); s_cap.len += h->size; }
    int flip = 0;
    if (h->type == SP_EVENT) {
        if (h->kind == EV_END) s_cap.draws++;
        else if (h->kind == EV_FLIP) flip = 1;
    } else if (h->type == SP_ACT) {
        const sp_act_rec* a = (const sp_act_rec*)p;
        if (h->kind == RSX_SPLIT_ACT_FLIP || (h->kind == RSX_SPLIT_ACT_WORD && (a->a == 0xE920u || a->a == 0xE924u))) flip = 1;
    }
    if (!flip) return;
    if (s_cap.boundaries++ < 4) fprintf(stderr, "[rsx-cap] frame boundary: record %u/%u, %u draws\n", h->type, h->kind, s_cap.draws);
    const unsigned long long now = cap_now_ms();
    if (!s_cap.overflow && cellGcm_flip_request_count() >= s_cap.after && s_cap.draws >= s_cap.min_draws && s_cap.draws * 100ull > s_cap.best * 115ull &&
        (!s_cap.last_ms || now - s_cap.last_ms >= (unsigned long long)s_cap.gap_s * 1000ull)) {
        cap_write();
        s_cap.best = s_cap.draws;
        s_cap.last_ms = cap_now_ms();
    }
    cap_frame_start(e);
}

static int cap_on_(void) { return s_cap.on; }
static void cap_exec_idle(void) { if (s_replay_on) __atomic_store_n(&s_sp_exec_cpu_ns, (LONG64)cap_thread_cpu_ns(), __ATOMIC_RELEASE); }

static void cap_init(void)
{
    const char* d = getenv("PS3_RSX_CAP");
    if (!d || !*d) return;
    const char* e;
    s_cap.dir = d;
    s_cap.min_draws = (e = getenv("PS3_RSX_CAP_MIN")) ? (u32)atoi(e) : 1500u;
    s_cap.gap_s = (e = getenv("PS3_RSX_CAP_GAP")) ? (u32)atoi(e) : 20u;
    s_cap.keep = (e = getenv("PS3_RSX_CAP_KEEP")) ? (u32)atoi(e) : 3u;
    if (!s_cap.keep) s_cap.keep = 1;
    s_cap.after = (e = getenv("PS3_RSX_CAP_AFTER")) ? (u32)atoi(e) : 0u;   /* flips before the first capture */
    s_cap.on = 1;
    fprintf(stderr, "[rsx-cap] armed: the heaviest frames (>= %u draws, +15%% over the best, every %u s at most) -> %s/cap_0..%u\n",
            s_cap.min_draws, s_cap.gap_s, d, s_cap.keep - 1u);
}

static void* cap_load(const char* path, size_t* n)
{
    FILE* f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); const long sz = ftell(f); fseek(f, 0, SEEK_SET);
    void* b = sz > 0 ? malloc((size_t)sz) : NULL;
    if (b && fread(b, 1, (size_t)sz, f) != (size_t)sz) { free(b); b = NULL; }
    fclose(f);
    if (b) *n = (size_t)sz;
    return b;
}

static int cmp_u64(const void* a, const void* b) { const u64 x = *(const u64*)a, y = *(const u64*)b; return x < y ? -1 : x > y; }

void rsx_split_replay_maybe(void)
{
    static int armed = -1;
    static u32 after;
    if (armed < 0) {
        const char* e = getenv("PS3_RSX_REPLAY");
        armed = e && *e;
        after = (e = getenv("PS3_RSX_REPLAY_AFTER")) ? (u32)atoi(e) : 600u;
    }
    if (!armed || cellGcm_flip_request_count() < after) return;
    armed = 0;
    const char* dir = getenv("PS3_RSX_REPLAY");
    const char* e;
    const int iters = (e = getenv("PS3_RSX_REPLAY_N")) ? atoi(e) : 20;
    char path[1100];
    size_t fn = 0, mn = 0;
    snprintf(path, sizeof path, "%s/frame.bin", dir);
    u8* fb = (u8*)cap_load(path, &fn);
    snprintf(path, sizeof path, "%s/mem.bin", dir);
    u8* mb = (u8*)cap_load(path, &mn);
    const cap_hdr* h = (const cap_hdr*)fb;
    if (!fb || !mb || fn < sizeof *h || h->magic != CAP_MAGIC || h->ver != CAP_VER || h->gcm_bytes != gcm_cap_state_size() + gcm_cap_2d_size() ||
        h->state_bytes != CAP_STATE_BYTES + sizeof(cap_scal) || sizeof *h + h->state_bytes + h->gcm_bytes + h->rec_bytes != fn) {
        fprintf(stderr, "[rsx-replay] %s: no capture, or one from another build\n", dir);
        _exit(3);
    }
    if (!rsx_split_drain_begin() || !s_sp.inited) { fprintf(stderr, "[rsx-replay] the split RSX is off: nothing to replay through\n"); _exit(3); }
    rsx_split_sync();
    const u8* st = fb + sizeof *h;
    const cap_scal* sc = (const cap_scal*)(st + CAP_STATE_BYTES);
    const u8* gs = st + h->state_bytes;
    const u8* rec = gs + h->gcm_bytes;
    const u32 nr = h->nregions;
    const u32* rea = (const u32*)mb; const u32* rsz = rea + nr;
    gcm_cap_state_load(gs);
    rsx_dispatch* en = rsx_draw_engine_dsp();
    s_replay_on = 1;
    fprintf(stderr, "[rsx-replay] %s: %u draws, %.1f MB of records, %u ranges / %.0f MB; %d iterations\n",
            dir, h->draws, (double)h->rec_bytes / 1e6, nr, (double)h->mem_bytes / 1e6, iters);
    u64* exec_cpu = (u64*)calloc((size_t)iters, sizeof(u64));
    u64* exec_wall = (u64*)calloc((size_t)iters, sizeof(u64));
    for (int it = 0; it < iters; it++) {
        /* memory, gcm state and the engine's dispatcher as they were at the frame's start */
        /* only the pages that differ: a write into a page the engine's write tracker (rsx_wtrack.c) watches
         * makes it hash that data again, and a whole copy every iteration made every page dirty -- the replay
         * then hashed what the game, which does not rewrite it, never does */
        const u8* src = (const u8*)(rsz + nr);
        size_t restored = 0;
        for (u32 i = 0; i < nr; i++) {
            for (u32 o = 0; o < rsz[i]; o += 4096u) {
                const u32 c = rsz[i] - o < 4096u ? rsz[i] - o : 4096u;
                u8* dst = vm_base + rea[i] + o;
                if (memcmp(dst, src + o, c)) { memcpy(dst, src + o, c); restored += c; }
            }
            src += rsz[i];
        }
        if (it < 3 || it == iters - 1) fprintf(stderr, "[rsx-replay] iteration %d: %.1f MB of memory put back\n", it, (double)restored / 1e6);
        gcm_cap_2d_load(gs + gcm_cap_state_size());
        /* this run's render targets out: the frame's are seeded from the captured memory (every iteration with
         * PS3_RSX_REPLAY_FRESH=1 -- each then is the captured frame exactly, at the cost of making the targets) */
        { static int fresh = -1; if (fresh < 0) { const char* v = getenv("PS3_RSX_REPLAY_FRESH"); fresh = v && *v == '1'; }
          if (it == 0 || fresh) rsx_draw_engine_drop_surfaces(); }
        /* PS3_RSX_REPLAY_STEP=<iteration>: from it on, the draw-by-draw dump (KZ_STEP_TRIGGER) is asked for */
        { static int step = -2; if (step == -2) { const char* v = getenv("PS3_RSX_REPLAY_STEP"); step = v ? atoi(v) : -1; }
          const char* tf = getenv("KZ_STEP_TRIGGER");
          if (step >= 0 && it == step && tf) { FILE* t = fopen(tf, "w"); if (t) fclose(t); } }
        const u32 off = (u32)(it + 1) << 24;   /* every iteration a new frame's generations */
        memcpy(en->regs, st, CAP_STATE_BYTES);
        en->current_primitive = sc->current_primitive; en->in_begin_end = (int)sc->in_begin_end;
        en->pair_packets = sc->pair_packets; en->vp_gen = sc->vp_gen + off; en->const_gen = sc->const_gen + off;
        if (en->dirty) { for (u32 w = 0; w < RSX_DSP_DIRTY_WORDS; w++) en->dirty[w] = ~0ull; en->dirty[RSX_DSP_DIRTY_WORDS] = (1ull << RSX_DSP_DIRTY_WORDS) - 1u; }
        g_rsx_dsp_tex_gen = sc->tgen + off; g_rsx_dsp_misc_gen = sc->mgen + off;
        const u64 c0 = cap_process_cpu_ns();
        const u64 e0 = (u64)__atomic_load_n(&s_sp_exec_cpu_ns, __ATOMIC_ACQUIRE);
        const u64 w0 = cap_wall_ns();
        /* PS3_RSX_REPLAY_SPLIT=<n>: a draw run longer than n goes as runs of n (the FIFO's 256-wide words) */
        static int split_n = -1; if (split_n < 0) { const char* e = getenv("PS3_RSX_REPLAY_SPLIT"); split_n = e ? atoi(e) : 0; }
        for (size_t p = 0; p < h->rec_bytes; ) {
            const sp_hdr* rh = (const sp_hdr*)(rec + p);
            if (split_n > 0 && rh->type == SP_EVENT && (rh->kind == EV_INDEX || rh->kind == EV_ARRAYS) &&
                ((const sp_event_rec*)rh)->b > (u32)split_n) {
                const sp_event_rec* src = (const sp_event_rec*)rh;
                for (u32 o = 0; o < src->b; o += (u32)split_n) {
                    sp_event_rec* ev = (sp_event_rec*)sp_alloc(rh->size);
                    memcpy(ev, rh, rh->size);
                    ev->a = src->a + o; ev->b = src->b - o < (u32)split_n ? src->b - o : (u32)split_n;
                    ev->s.vp_gen += off; ev->s.const_gen += off; ev->s.tgen += off; ev->s.mgen += off;
                    sp_commit((const u8*)ev);
                }
                p += rh->size;
                continue;
            }
            u8* d = sp_alloc(rh->size);
            memcpy(d, rh, rh->size);
            if (rh->type == SP_EVENT) {
                sp_event_rec* ev = (sp_event_rec*)d;
                ev->s.vp_gen += off; ev->s.const_gen += off; ev->s.tgen += off; ev->s.mgen += off;
            }
            sp_commit(d);
            p += rh->size;
        }
        sp_publish();
        sp_wait_r(s_sp.wl);
        const u64 w1 = cap_wall_ns();
        const u64 e1 = (u64)__atomic_load_n(&s_sp_exec_cpu_ns, __ATOMIC_ACQUIRE);
        if (g_rsx_drain_end_hook) g_rsx_drain_end_hook();   /* the Vulkan recording worker done, as at a drain's end */
        const u64 w1b = cap_wall_ns();
        if (it == 0) { snprintf(path, sizeof path, "%s/replay0.ppm", dir); rsx_vulkan_backend_dump_next(path); }   /* the faithful one */
        else if (it == iters - 1) { snprintf(path, sizeof path, "%s/replay.ppm", dir); rsx_vulkan_backend_dump_next(path); }
        rsx_draw_engine_set_last_flip_buffer(sc->flip_buffer);
        if (it == iters - 1) { void rsx_draw_engine_present_debug(u32 buf); rsx_draw_engine_present_debug(sc->flip_buffer); }
        rsx_vulkan_backend_present();
        const u64 w2 = cap_wall_ns();
        const u64 c1 = cap_process_cpu_ns();
        exec_wall[it] = w1 - w0; exec_cpu[it] = e1 - e0;
        if (!e0) exec_cpu[it] = 0;   /* the first: no baseline yet */
        fprintf(stderr, "[rsx-replay] iteration %d: exec %.2f ms wall, %.2f ms CPU; recording worker +%.2f ms; present %.2f ms; process CPU %.2f ms\n",
                it, (double)(w1 - w0) / 1e6, (double)exec_cpu[it] / 1e6, (double)(w1b - w1) / 1e6, (double)(w2 - w1b) / 1e6, (double)(c1 - c0) / 1e6);
    }
    if (iters > 3) {
        const int n = iters - 3;
        qsort(exec_wall + 3, (size_t)n, sizeof(u64), cmp_u64); qsort(exec_cpu + 3, (size_t)n, sizeof(u64), cmp_u64);
        fprintf(stderr, "[rsx-replay] median of iterations 3..%d: exec %.2f ms wall, %.2f ms CPU (min %.2f / max %.2f wall)\n",
                iters - 1, (double)exec_wall[3 + n / 2] / 1e6, (double)exec_cpu[3 + n / 2] / 1e6,
                (double)exec_wall[3] / 1e6, (double)exec_wall[3 + n - 1] / 1e6);
    }
    fflush(stderr);
    _exit(0);
}
#else   /* not Windows: one thread, as before */
int (*g_rsx_diag_backend)(char* buf, int size);
void rsx_diag_thread_here(int who) { (void)who; }
void rsx_diag_wait(const char* what) { (void)what; }
int  rsx_stall_snapshot(char* buf, int size) { (void)buf; (void)size; return 0; }
int  rsx_split_drain_begin(void) { return 0; }
void rsx_split_release(void) {}
void rsx_split_burst(u32 method, int incr, const u32* be_words, u32 count) { (void)method; (void)incr; (void)be_words; (void)count; }
void rsx_split_method(u32 method, u32 arg) { (void)method; (void)arg; }
void rsx_split_draw_run(int indexed, u32 first, u32 count) { (void)indexed; (void)first; (void)count; }
void rsx_split_act(u32 kind, u32 a, u32 b, u32 c) { (void)kind; (void)a; (void)b; (void)c; }
void rsx_split_wait_labels(void) {}
void rsx_split_wait_label(u32 la) { (void)la; }
int  rsx_split_idle(void) { return 1; }
void rsx_split_publish(void) {}
void rsx_split_sync(void) {}
void rsx_split_replay_maybe(void) {}
#endif
