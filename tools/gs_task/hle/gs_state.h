/* gs_state.h -- gs_task's state as plain C variables (2026-12-25). The native main loop (../engine/gs_loop.inc)
 * and the native commands (gs_hle.c) keep everything here, in host byte order; the task's local store is not
 * read. Only the task's own code (a fallback, the A/B tests, the generated loop with DS_GS_LOOP_C=0) still runs
 * on the local store: gs_state_to_ls() writes this state there at the task's addresses before it, and
 * gs_state_from_ls() takes it back after.
 *
 * Where the task keeps each field (pool P = LS 0x0BC90):
 *   cons..nlines      P+0x00 .. P+0x28 (P+0x10, the ring read in flight, is always 0 here: reads complete at once)
 *   slot126           P+0x30 + 32 k: the commands 126 stored (slot 0's bytes 16..31 = type 11's v0, LS 0xBCD0)
 *   cmd               P+0x90: the command being run
 *   end_flag          P+0xBC (command 128 sets it)      workers  P+0xC0 (the task's running workers: 0 here)
 *   ring5_*           P+0xC8 / +0xCC / +0xD0: type 5's ring base, its IO offset, the cursor; io_base P+0xD4
 *   frame, f748       P+0x740, P+0x748
 *   queue             LS P+0x0C's address (0x36780): 32 lines of 128 bytes, ring copies (big-endian bytes)
 *   line              LS 0x37780: the copy of the ring line read last (the PPU's bytes)
 *   vc                LS 0xC450: constants 0x14..0x1B, then 0x1C..0x23, as last sent (types 9, 11; type 10 reads)
 *   k50               LS 0xC550: constants 0x50..0x53 as last sent, then the two texture-animation caches
 *   table             LS 0xC5B0: the constant table, 256 vec4 (type 4 writes; 5 reads; 8, 9, 11 write entries
 *                     16..18, 20.., 28..; 7 and 3 write 80..83 = LS 0xCAB0)
 * Command 128 also clears the task's transfer records (0x1C904, 0x26A04, 48 records at 0xD608): only the task's
 * own code reads them, so here it is a flag, applied by gs_state_to_ls(). */
#pragma once
#include <stdint.h>
#include <string.h>

typedef struct gs_state {
    uint32_t cons, prod, free_lines, qb, ring_lo, ring_hi, ring_line, chunk, nlines, slot;
    uint8_t  slot126[3][32];
    uint8_t  cmd[32];
    uint32_t end_flag, workers, ring5_base, ring5_io, ring5_cur, io_base, frame, f748;
    int      records_reset;         /* a command 128 since the last gs_state_to_ls */
    uint8_t  queue[32][128];
    uint8_t  line[128];
    uint32_t vc[16][4], k50[6][4], table[256][4];
    uint32_t t3_wave[6], t3_b880[4];  /* constants of the task's image type 3 reads: its sine polynomial (lane 0 of
                                       * LS 0xB820..0xB870) and the default of its second vector (LS 0xB880) */
} gs_state;

#define GS_P 0x0BC90u
static inline uint32_t gs_be32(const uint8_t* p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static inline void gs_wbe32(uint8_t* p, uint32_t v) { p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v; }
static inline uint32_t gs_lsr(const uint8_t* ls, uint32_t a) { return gs_be32(ls + (a & 0x3FFFCu)); }
static inline void gs_lsw(uint8_t* ls, uint32_t a, uint32_t v) { gs_wbe32(ls + (a & 0x3FFFCu), v); }
static inline void gs_vecs_to(uint8_t* ls, uint32_t a, const uint32_t (*v)[4], uint32_t n)
{
    for (uint32_t i = 0; i < n; i++) for (uint32_t k = 0; k < 4; k++) gs_lsw(ls, a + 16u * i + 4u * k, v[i][k]);
}
static inline void gs_vecs_from(const uint8_t* ls, uint32_t a, uint32_t (*v)[4], uint32_t n)
{
    for (uint32_t i = 0; i < n; i++) for (uint32_t k = 0; k < 4; k++) v[i][k] = gs_lsr(ls, a + 16u * i + 4u * k);
}

/* what the commands use: the caches, the table, the command-126 slots, type 5's ring, the IO base, the workers */
static inline void gs_state_from_ls_cmd(gs_state* s, const uint8_t* ls)
{
    memcpy(s->slot126, ls + GS_P + 0x30u, sizeof s->slot126);
    s->workers = gs_lsr(ls, GS_P + 0xC0u);
    s->ring5_base = gs_lsr(ls, GS_P + 0xC8u); s->ring5_io = gs_lsr(ls, GS_P + 0xCCu);
    s->ring5_cur = gs_lsr(ls, GS_P + 0xD0u); s->io_base = gs_lsr(ls, GS_P + 0xD4u);
    gs_vecs_from(ls, 0xC450u, s->vc, 16); gs_vecs_from(ls, 0xC550u, s->k50, 6); gs_vecs_from(ls, 0xC5B0u, s->table, 256);
    for (uint32_t i = 0; i < 6; i++) s->t3_wave[i] = gs_lsr(ls, 0xB820u + 16u * i);
    for (uint32_t i = 0; i < 4; i++) s->t3_b880[i] = gs_lsr(ls, 0xB880u + 4u * i);
}
static inline void gs_state_to_ls_cmd(const gs_state* s, uint8_t* ls)
{
    memcpy(ls + GS_P + 0x30u, s->slot126, sizeof s->slot126);
    gs_lsw(ls, GS_P + 0xC8u, s->ring5_base); gs_lsw(ls, GS_P + 0xCCu, s->ring5_io);
    gs_lsw(ls, GS_P + 0xD0u, s->ring5_cur); gs_lsw(ls, GS_P + 0xD4u, s->io_base);
    gs_vecs_to(ls, 0xC450u, s->vc, 16); gs_vecs_to(ls, 0xC550u, s->k50, 6); gs_vecs_to(ls, 0xC5B0u, s->table, 256);
}
/* everything (the main loop's part too) */
static inline void gs_state_from_ls(gs_state* s, const uint8_t* ls)
{
    gs_state_from_ls_cmd(s, ls);
    s->cons = gs_lsr(ls, GS_P); s->prod = gs_lsr(ls, GS_P + 4u); s->free_lines = gs_lsr(ls, GS_P + 8u);
    s->qb = gs_lsr(ls, GS_P + 0x0Cu);
    if (gs_lsr(ls, GS_P + 0x10u)) s->free_lines++;          /* a ring read in flight: its queue line back (read again) */
    s->ring_lo = gs_lsr(ls, GS_P + 0x14u); s->ring_hi = gs_lsr(ls, GS_P + 0x18u); s->ring_line = gs_lsr(ls, GS_P + 0x1Cu);
    s->chunk = gs_lsr(ls, GS_P + 0x20u); s->nlines = gs_lsr(ls, GS_P + 0x24u); s->slot = gs_lsr(ls, GS_P + 0x28u);
    memcpy(s->cmd, ls + GS_P + 0x90u, 32);
    s->end_flag = gs_lsr(ls, GS_P + 0xBCu); s->frame = gs_lsr(ls, GS_P + 0x740u); s->f748 = gs_lsr(ls, GS_P + 0x748u);
    memcpy(s->queue, ls + (s->qb & 0x3FF80u), sizeof s->queue);
    memcpy(s->line, ls + 0x37780u, 128);
    s->records_reset = 0;
}
static inline void gs_state_to_ls(gs_state* s, uint8_t* ls)
{
    gs_state_to_ls_cmd(s, ls);
    gs_lsw(ls, GS_P, s->cons); gs_lsw(ls, GS_P + 4u, s->prod); gs_lsw(ls, GS_P + 8u, s->free_lines);
    gs_lsw(ls, GS_P + 0x0Cu, s->qb); gs_lsw(ls, GS_P + 0x10u, 0);
    gs_lsw(ls, GS_P + 0x14u, s->ring_lo); gs_lsw(ls, GS_P + 0x18u, s->ring_hi); gs_lsw(ls, GS_P + 0x1Cu, s->ring_line);
    gs_lsw(ls, GS_P + 0x20u, s->chunk); gs_lsw(ls, GS_P + 0x24u, s->nlines); gs_lsw(ls, GS_P + 0x28u, s->slot);
    memcpy(ls + GS_P + 0x90u, s->cmd, 32);
    gs_lsw(ls, GS_P + 0xBCu, s->end_flag); gs_lsw(ls, GS_P + 0x740u, s->frame); gs_lsw(ls, GS_P + 0x748u, s->f748);
    memcpy(ls + (s->qb & 0x3FF80u), s->queue, sizeof s->queue);
    memcpy(ls + 0x37780u, s->line, 128);
    if (s->records_reset) {                                  /* 0x054A0 + 0x03B40, as of the last command 128 */
        for (uint32_t i = 0; i < 4; i++) gs_lsw(ls, 0x1C904u + 44u * i, 0);
        for (uint32_t i = 0; i < 7; i++) gs_lsw(ls, 0x26A04u + 40u * i, 0);
        for (uint32_t r = 0xD608u; r != 0x1C908u; r += 1296u) {
            gs_lsw(ls, r, 0); gs_lsw(ls, r + 4u, 0); gs_lsw(ls, r + 8u, s->frame - 1u); gs_lsw(ls, r + 20u, 0);
            ls[r + 18u] = 0; ls[r + 19u] = 0;
        }
        s->records_reset = 0;
    }
}

/* 0x06248 on the local store: the task's output slots (12 x 64 B at P+0xB0) whose DMA is done -- all, here --
 * go to state 3 and leave the tag mask P+0xB8. Only the task's own code uses them: run once at the takeover
 * and after the task's code ran (the native loop does not poll them). */
static inline void gs_ls_out_poll(uint8_t* ls)
{
    const uint32_t base = gs_lsr(ls, GS_P + 0xB0u);
    while (gs_lsr(ls, GS_P + 0xB8u)) {
        const uint32_t tags = gs_lsr(ls, GS_P + 0xB8u);
        for (uint32_t s = 0; s < 768u; s += 64u)
            if (gs_lsr(ls, base + s) == 2u && (tags & gs_lsr(ls, base + s + 8u))) {
                gs_lsw(ls, base + s, 3u);
                gs_lsw(ls, GS_P + 0xB8u, gs_lsr(ls, GS_P + 0xB8u) & ~gs_lsr(ls, base + s + 8u));
            }
        if (gs_lsr(ls, GS_P + 0xB8u) == tags) break;          /* (a tag no slot in state 2 holds: as the task, left) */
    }
}
