/* gs_loop.inc -- gs_task's main loop (0x07B00 and the functions only it calls) in C, on plain variables: the
 * state is a gs_state (../hle/gs_state.h, which says where the task kept each field). Checked against the
 * task's own loop (the generated translation) by ../hle/loop_test.c.
 *
 * The PPU writes 32-byte commands four to a 128-byte ring line; a line is taken (copied into the queue) once
 * its fourth command is there, read again until then. Every 16 KB of ring read is zeroed (the PPU waits for
 * zero before it writes there again): bytes 128.. first, the first line last (fenced).
 *
 * The includer provides:
 *   gs_state* gl_st                                         the state
 *   uint32_t nt_svc(spu_context*, uint8_t* vm, r3)          the SPURS kernel: 3 yield, 1 wait for a signal, 0 exit
 *   static void gl_line_copy(spu_context*, uint8_t* dst, uint32_t ea)   a consistent copy of a ring line
 *   static void gl_put(spu_context*, uint32_t ea, const void* src, uint32_t n, int fenced)   a PUT
 *   static int  gl_signal_pending(spu_context*)            0x0B6E0: news from the PPU?
 *   static void gl_dispatch(spu_context*, const uint8_t* cmd)   0x079B0: one command
 *   static void gl_own(spu_context*)                       one pass of the task's own code for workers it left
 *                                                         running (0x06248, 0x06200, 0x06990, 0x04F00)
 *   uint8_t* vm_base                                        guest memory */
static const uint8_t gl_zeros[4096];

/* 0x06398: zero the 16 KB chunk (tag 29 from the task's zero buffer: the first 128 bytes last, fenced) */
static void gl_zero_chunk(spu_context* c, uint32_t ea)
{
    gl_put(c, ea + 128u, gl_zeros, 4096u - 128u, 0);
    for (uint32_t o = 4096u; o < 16384u; o += 4096u) gl_put(c, ea + o, gl_zeros, 4096u, 0);
    gl_put(c, ea, gl_zeros, 128u, 1);
}
/* 0x06468: the ring line was taken -- on to the next (wrapping at the end), one more queue line filled; every
 * 128 lines the chunk behind is zeroed and the next one starts */
static void gl_ring_advance(spu_context* c, gs_state* s)
{
    s->ring_line += 128u;
    if (s->ring_line == s->ring_hi) s->ring_line = s->ring_lo;
    s->prod = s->prod + 1u == 32u ? 0u : s->prod + 1u;
    if (++s->nlines == 128u) {
        s->nlines = 0;
        gl_zero_chunk(c, s->chunk);
        s->chunk += 16384u;
        if (s->chunk == s->ring_hi) s->chunk = s->ring_lo;
    }
}
/* 0x06550 (+ 0x06350): read the ring line into the queue's producer line when a queue line is free (the read
 * completes at once here: the task's two halves, issue and take, are one) */
static void gl_ring_poll(spu_context* c, gs_state* s)
{
    if (!s->free_lines) return;
    gl_line_copy(c, s->line, s->ring_line & ~127u);
    uint8_t* q = s->queue[s->prod & 31u];
    memcpy(q, s->line, 128);
    if (!gs_be32(q + 0x60)) return;                          /* not all four commands yet: read again later */
    s->free_lines--;
    gl_ring_advance(c, s);
}
/* 0x05A40 (+ 0x05418): the next command of the queue, copied to s->cmd (NULL: none); a line done is zeroed
 * and freed */
static const uint8_t* gl_fetch(gs_state* s)
{
    uint8_t* line = s->queue[s->cons & 31u];
    const uint8_t* a = line + ((s->slot & 3u) << 5);
    if (!gs_be32(a)) return NULL;
    memcpy(s->cmd, a, 32);
    if (++s->slot < 4u) return s->cmd;
    s->slot = 0;
    memset(line, 0, 128);
    s->cons = s->cons + 1u == 32u ? 0u : s->cons + 1u;
    s->free_lines++;
    return s->cmd;
}
/* 0x054A0 (+ 0x03B40): command 128, the frame's end -- counted; the constant caches to FLT_MAX; the task's
 * transfer records cleared (gs_state.h: a flag) */
static void gl_cmd128(gs_state* s)
{
    s->end_flag = 1u; s->frame++; s->f748 = 0;
    s->records_reset = 1;
    for (uint32_t i = 0; i < 6; i++) for (uint32_t k = 0; k < 4; k++) s->k50[i][k] = 0x7F7FFFFFu;
}
/* 0x069D8: until no worker of the task's own code runs */
static unsigned long gl_n_own;
static void gl_drain(spu_context* c, gs_state* s)
{
    while (s->workers) { gl_ring_poll(c, s); gl_n_own++; gl_own(c); }
}
static unsigned long gl_n_cmd, gl_n_yield, gl_n_wait;
/* 0x07B00 from its first call of 0x06200 (where the task is taken over), then 0x07C50: the end */
static void gs_loop_c(spu_context* c)
{
    gs_state* const s = gl_st;
    for (int first = 1;; first = 0) {
        if (!first) gl_ring_poll(c, s);
        if (s->workers) { gl_n_own++; gl_own(c); }
        while (s->workers <= 11u) {
            const uint8_t* cmd = gl_fetch(s);
            if (!cmd) break;
            gl_n_cmd++;
            const uint32_t t = gs_be32(cmd);
            if (t == 1u) { gl_drain(c, s); goto end; }
            if (t == 128u) { gl_drain(c, s); gl_cmd128(s); }
            else if (t == 126u) {                             /* 0x05A20: kept in slot w1 (P+0x30 + 32 w1) */
                const uint32_t k = gs_be32(cmd + 4);
                if (k < 3u) memcpy(s->slot126[k], cmd, 32);
                else if (k != 3u) { static int n; if (n++ < 4) fprintf(stderr, "[gs-loop] command 126 slot %u: past the three slots, ignored\n", k); }
                /* (slot 3 is P+0x90: the command's own copy, the same bytes) */
            }
            else gl_dispatch(c, cmd);
        }
        if (s->workers) { gl_n_own++; gl_own(c); }
        gl_n_yield++;
        if (nt_svc(c, vm_base, 3u) & 2u) {                   /* 0x0B6C0: nothing else to run -- wait (0x0B678) */
            if (!gl_signal_pending(c)) { gl_n_wait++; nt_svc(c, vm_base, 1u); }
        }
    }
end:
    nt_svc(c, vm_base, 0u);                                   /* 0x0B640: exit */
}
