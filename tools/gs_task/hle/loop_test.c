/* loop_test.c -- gs_task's main loop in C (../engine/gs_loop.inc) against the task's own (the generated
 * whole-task translation, lift/spu/zz_nt_gs/gs_task_gen.inc), each run alone on the same start: the local-store
 * snapshot, a guest memory with the PPU's ring, and a simulated PPU that writes commands into the ring a few at
 * a time on each call of the SPURS kernel (so lines are read while half written), then command 1 (the end).
 * Each run logs the commands it dispatched (0x079B0) and its DMA; after both: the logs, the local store and the
 * ring must be equal.
 *   loop_test <ls snapshot> <gs_task_gen.inc's directory is compiled in> [commands] [seed]   */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>
#include <sys/mman.h>
#include "spu_helpers.h"
#include "gs_state.h"

uint8_t* vm_base;
#define RING_LO 0x42000080u
#define RING_HI 0x42200080u
#define GUEST_SZ 0x42300000ull

/* ---- what a run did */
typedef struct { uint32_t kind, a, b, c, d; uint8_t cmd[32]; } ev;   /* kind 1 dispatch, 2 DMA, 3 svc */
static ev* s_ev; static size_t s_nev, s_cap;
static void log_ev(uint32_t k, uint32_t a, uint32_t b, uint32_t c, uint32_t d, const uint8_t* cmd)
{
    if (s_nev == s_cap) { s_cap = s_cap ? s_cap * 2 : 1 << 16; s_ev = realloc(s_ev, s_cap * sizeof *s_ev); }
    ev* e = &s_ev[s_nev++]; e->kind = k; e->a = a; e->b = b; e->c = c; e->d = d;
    if (cmd) memcpy(e->cmd, cmd, 32); else memset(e->cmd, 0, 32);
}

/* ---- the simulated PPU: N commands, written one 32-byte slot at a time (its type word last) from the ring line
 * the task reads next; on each kernel call it writes 0..7 more */
static uint32_t s_n_cmds, s_written, s_wr_ea, s_rng, s_kcalls;
static uint32_t rnd(void) { s_rng = s_rng * 1103515245u + 12345u; return s_rng >> 8; }
static void put32(uint32_t ea, uint32_t v) { v = __builtin_bswap32(v); memcpy(vm_base + ea, &v, 4); }
static void ppu_write(unsigned k)
{
    for (unsigned i = 0; i < k && s_written < s_n_cmds; i++) {
        const uint32_t n = s_written;
        uint32_t t;
        if (n + 1 == s_n_cmds) t = 1;                      /* the end */
        else { const uint32_t r = rnd() % 16; t = r == 0 ? 128 : r == 1 ? 126 : r == 2 ? 2 : 3 + r % 14; }
        for (int w = 1; w < 8; w++) put32(s_wr_ea + 4 * w, t == 126 && w == 1 ? rnd() % 3 : (n << 8) ^ rnd());
        put32(s_wr_ea, t);
        s_written++;
        s_wr_ea += 32; if (s_wr_ea == RING_HI) s_wr_ea = RING_LO;
    }
}

/* ---- the protocol the generated task calls */
static jmp_buf s_done;
static spu_context* s_c;
uint32_t nt_mfc(spu_context* c, uint8_t* vm, uint32_t cmd, uint32_t lsa, uint32_t eah, uint32_t eal, uint32_t size, uint32_t tag)
{
    (void)vm; (void)eah;
    const uint32_t k = cmd & 0xFFu; lsa &= 0x3FFFFu;
    if (k == 0xD0u) { memcpy(SPU_LS_BASE(c) + (lsa & ~127u), vm_base + (eal & ~127u), 128); return 4; }   /* GETLLAR */
    log_ev(2, k, lsa, eal, size | tag << 24, NULL);
    if ((k & 0xF0u) == 0x40u) { memcpy(SPU_LS_BASE(c) + lsa, vm_base + eal, size); return 0; }
    if ((k & 0xF0u) == 0x20u) { memcpy(vm_base + eal, SPU_LS_BASE(c) + lsa, size); return 0; }
    fprintf(stderr, "unexpected DMA %X\n", k); exit(2);
}
void nt_out(spu_context* c, uint8_t* vm, uint32_t ch, uint32_t v) { (void)c; (void)vm; (void)ch; (void)v; }
uint32_t nt_in(spu_context* c, uint8_t* vm, uint32_t ch) { (void)c; (void)vm; (void)ch; return 0; }
static uint32_t lsw(spu_context* c, uint32_t a) { uint32_t v; memcpy(&v, SPU_LS_BASE(c) + (a & 0x3FFFCu), 4); return __builtin_bswap32(v); }
static gs_state s_st;
static gs_state* const gl_st = &s_st;
static int s_c_loop;                       /* the run is the C loop's: its state is s_st, not the local store */
static int ring_has_new(spu_context* c)   /* as zz_nt_gs's */
{
    const uint32_t ea = (s_c_loop ? s_st.ring_line : lsw(c, 0xBC90u + 0x1C)) & ~127u;
    const uint8_t* g = vm_base + ea; const uint8_t* l = s_c_loop ? s_st.line : SPU_LS_BASE(c) + 0x37780u;
    static const uint8_t z[32];
    for (int k = 0; k < 4; k++) if (memcmp(g + 32 * k, z, 32) && memcmp(g + 32 * k, l + 32 * k, 32)) return 1;
    return 0;
}
static uint32_t s_idle;
uint32_t nt_svc(spu_context* c, uint8_t* vm, uint32_t r3)
{
    (void)vm;
    log_ev(3, r3, 0, 0, 0, NULL);
    if (r3 == 0) longjmp(s_done, 1);
    s_kcalls++;
    if (s_written < s_n_cmds) { ppu_write(rnd() % 8); s_idle = 0; }
    else if (++s_idle > 100000) { fprintf(stderr, "no progress: %u of %u commands written, the task idles\n", s_written, s_n_cmds); longjmp(s_done, 2); }
    if (r3 == 3) return ring_has_new(c) ? 0u : 2u;
    return 0;
}
static void dispatch(spu_context* c, uint32_t lsa) { log_ev(1, 0, 0, 0, 0, SPU_LS_BASE(c) + (lsa & 0x3FFF0u)); }
int spu_native_entry(spu_context* c, uint32_t addr)
{
    if (addr == 0x79B0u) { dispatch(c, c->gpr[4]._u32[0]); return 1; }
    if (addr == 0xB6E0u) { for (int k = 0; k < 4; k++) c->gpr[3]._u32[k] = 0; c->gpr[3]._u32[0] = (uint32_t)ring_has_new(c); return 1; }
    return 0;
}
#include "gs_task_gen.inc"

/* ---- the C loop's hooks */
static void gl_line_copy(spu_context* c, uint8_t* dst, uint32_t ea) { (void)c; memcpy(dst, vm_base + ea, 128); }
static int gl_signal_pending(spu_context* c) { return ring_has_new(c); }
static void gl_dispatch(spu_context* c, const uint8_t* cmd) { (void)c; log_ev(1, 0, 0, 0, 0, cmd); }
/* logged as the task's PUTs: from its zero buffer (LS 0x37800), tag 29, PUTF (0x22) for the fenced one */
static void gl_put(spu_context* c, uint32_t ea, const void* src, uint32_t n, int fenced)
{
    (void)c; log_ev(2, fenced ? 0x22u : 0x20u, 0x37800u, ea, n | 29u << 24, NULL); memcpy(vm_base + ea, src, n);
}
static void gl_own(spu_context* c) { (void)c; fprintf(stderr, "the C loop ran the task's own code (not expected here)\n"); exit(3); }
#include "../engine/gs_loop.inc"

/* ---- a run */
typedef struct { uint8_t* ls; uint8_t* guest; ev* evs; size_t nev; int how; unsigned long kcalls; } run_t;
static run_t run(const uint8_t* snap, uint32_t ncmd, uint32_t seed, int gen)
{
    run_t r = {0};
    vm_base = mmap(NULL, GUEST_SZ, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    spu_context* c = aligned_alloc(128, (sizeof(spu_context) + 127) & ~(size_t)127);
    memset(c, 0, sizeof *c); c->ls = c->ls_store; c->image_id = 4; s_c = c;
    uint8_t* ls = SPU_LS_BASE(c);
    memcpy(ls, snap, 256 * 1024);
    /* the start: no worker, no read in flight, every queue line free and empty, the ring read from P+0x1C */
    const uint32_t P = 0xBC90u;
    #define W(a, v) do { uint32_t _v = __builtin_bswap32(v); memcpy(ls + (a), &_v, 4); } while (0)
    W(P + 0xC0, 0); W(P + 0x10, 0); W(P + 0x08, 32); W(P + 0x28, 0);
    memset(ls + lsw(c, P + 0x0C), 0, 32 * 128);
    for (int i = 0; i < 4; i++) W(0x1C900u + 44u * i + 8, 0);
    for (int i = 0; i < 7; i++) W(0x26A00u + 40u * i + 8, 0);
    memset(ls + 0x37780u, 0, 128);
    /* the registers at 0x07B00's call of 0x06200: r80 = P, its frame (its saved link: 0x07C50) */
    c->gpr[80] = spu_link(P); c->gpr[1] = spu_link(0x3FE00u); c->gpr[0] = spu_link(0x7B2Cu); c->gpr[3] = spu_link(P);
    W(0x3FE40u, 0x7C50u);
    s_n_cmds = ncmd; s_written = 0; s_wr_ea = lsw(c, P + 0x1C) & ~127u; s_rng = seed; s_kcalls = 0; s_idle = 0;
    s_nev = 0; s_ev = NULL; s_cap = 0;
    ppu_write(5);
    s_c_loop = !gen;
    if (!gen) { gs_ls_out_poll(ls); gs_state_from_ls(&s_st, ls); }   /* as the engine's takeover */
    const int j = setjmp(s_done);
    if (!j) { if (gen) gs_task_gen(c, vm_base, 0x6200u); else gs_loop_c(c); r.how = 9; }
    else r.how = j;
    if (!gen) gs_state_to_ls(&s_st, ls);   /* the C loop's state where the task keeps it, to compare */
    s_c_loop = 0;
    r.ls = ls; r.guest = vm_base; r.evs = s_ev; r.nev = s_nev; r.kcalls = s_kcalls;
    return r;
}
int main(int argc, char** argv)
{
    if (argc < 2) { fprintf(stderr, "usage: loop_test <ls snapshot> [commands] [seed]\n"); return 1; }
    static uint8_t snap[256 * 1024];
    FILE* f = fopen(argv[1], "rb"); if (!f || fread(snap, 1, sizeof snap, f) != sizeof snap) { perror(argv[1]); return 1; }
    fclose(f);
    const uint32_t ncmd = argc > 2 ? (uint32_t)atoi(argv[2]) : 20000u, seed = argc > 3 ? (uint32_t)atoi(argv[3]) : 1u;
    const run_t A = run(snap, ncmd, seed, 1), B = run(snap, ncmd, seed, 0);
    printf("task's loop: ended %s, %zu events, %lu kernel calls | C loop: ended %s, %zu events, %lu kernel calls\n",
           A.how == 1 ? "by command 1" : "badly", A.nev, A.kcalls, B.how == 1 ? "by command 1" : "badly", B.nev, B.kcalls);
    int bad = 0;
    for (int kind = 1; kind <= 2; kind++) {   /* the dispatched commands and the DMA, in order */
        size_t ia = 0, ib = 0, n = 0;
        for (;;) {
            while (ia < A.nev && A.evs[ia].kind != (uint32_t)kind) ia++;
            while (ib < B.nev && B.evs[ib].kind != (uint32_t)kind) ib++;
            if (ia == A.nev || ib == B.nev) {
                if (ia != A.nev || ib != B.nev) { printf("%s: one run has more (%zu equal before)\n", kind == 1 ? "dispatched commands" : "DMA", n); bad++; }
                break;
            }
            const ev *x = &A.evs[ia], *y = &B.evs[ib];
            if (x->a != y->a || x->b != y->b || x->c != y->c || x->d != y->d || memcmp(x->cmd, y->cmd, 32)) {
                printf("%s #%zu differs: task %X %X %08X %X type %02X | C %X %X %08X %X type %02X\n", kind == 1 ? "dispatched command" : "DMA", n,
                       x->a, x->b, x->c, x->d, x->cmd[3], y->a, y->b, y->c, y->d, y->cmd[3]);
                bad++; break;
            }
            n++; ia++; ib++;
        }
        printf("%s: %zu equal\n", kind == 1 ? "dispatched commands" : "DMA (zeroing)", n);
    }
    uint32_t lsd = 0, l0 = 0;
    /* (not compared: LS 0x2FD0, the kernel exit's argument the task writes at its end, 0x0B640) */
    for (uint32_t a = 0; a < 0x3E000u; a++) if (A.ls[a] != B.ls[a] && !(a >= 0x2FD0u && a < 0x2FD4u)) { if (!lsd++) l0 = a; }
    printf("local store: %u bytes differ%s", lsd, lsd ? "" : "\n");
    if (lsd) { printf(" (first %05X: task %02X C %02X)\n", l0, A.ls[l0], B.ls[l0]); bad++; }
    uint32_t gd = 0, g0 = 0;
    for (uint32_t a = RING_LO; a < RING_HI; a++) if (A.guest[a] != B.guest[a]) { if (!gd++) g0 = a; }
    printf("ring: %u bytes differ%s", gd, gd ? "" : "\n");
    if (gd) { printf(" (first %08X)\n", g0); bad++; }
    if (A.how != 1 || B.how != 1) bad++;
    printf("%s\n", bad ? "DIFFERENT" : "SAME");
    return bad ? 1 : 0;
}
