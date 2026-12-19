/* (Dead Souls) cri_video_native.c -- the CRI movie decoder (spu_0009, image 10) through libavcodec.
 *
 * The SPU task decodes an MPEG-1 picture with two SPUs sharing its 45 slices: each takes the next slice
 * index from an atomic counter in main memory (0x257D8, called from 0x03C6C with the counter's address
 * in r4), decodes it, and when the index reaches the slice count (LS 0x2D900) goes to the picture's end
 * (0x03D58), signals the PPU and returns. Here the first claim of a picture decodes the WHOLE picture
 * with libavcodec into the output planes of the picture's descriptor (LS 0x29280) and answers "no slice
 * left"; the other SPU's claims wait for it and get the same answer. Everything else -- the command
 * queues, the PPU signals, the YUV->RGBA converter (spu_0008) -- is the game's own code, unchanged.
 *
 * Checked offline (tools/cri): libavcodec's pictures equal the SPU's to IDCT rounding (66 dB, max 2-3
 * levels on ~1.5% of luma pixels); AV_CODEC_FLAG_LOW_DELAY gives each picture in decode order, as the
 * game expects it in its descriptor right after its command.
 *
 * Descriptor (80 bytes, BE words): 0 type, 1 slice table (entries at +0x280, 128 bytes each: offset of
 * the slice in the picture, its address, bytes to the ring's end, ring base, picture size), then three plane sets
 * (Cb, Cr, Y, chroma stride << 16 | luma stride): 2-5 forward reference, 6-9 backward, 10-13 the output. Sequence header:
 * LS 0x2D400. DS_CRI_NATIVE=0: off (the SPU decodes). */
#include "spu_context.h"
#include "spu_helpers.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>

#if __has_include(<libavcodec/avcodec.h>)
#include <libavcodec/avcodec.h>
#define CRI_HAVE_AV 1
#else
#define CRI_HAVE_AV 0
#endif

int spu_native_register(int image_id, uint32_t addr, int (*fn)(spu_context*));
extern uint8_t* vm_base;

#if CRI_HAVE_AV
static inline uint32_t be32(const uint8_t* p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static inline void wbe32(uint8_t* p, uint32_t v) { p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v; }

/* one decoder per stream (its input ring) */
#define CRI_STREAMS 4
static struct cri_stream {
    uint32_t ring;                 /* the ring base (slice entry word 3) */
    AVCodecContext* c;
    AVFrame* f;
    AVPacket* p;
    uint8_t seq[256]; int seq_len;
    uint64_t pictures, errors;
} s_st[CRI_STREAMS];
static pthread_mutex_t s_mx = PTHREAD_MUTEX_INITIALIZER;
static uint8_t* s_buf; static size_t s_buf_cap;
static uint64_t s_last_key;       /* the picture decoded last (its first slice's address + output Y) */

/* DS_CRI_SHADOW=<dir>: compare mode. libavcodec decodes each picture into private planes only; the SPU decodes
 * as without this file. At the next picture's first claim the SPU's output of the previous one is complete: the
 * two are compared ([cri-shadow] lines) and, for a few pictures, both are written to <dir> for offline study. */
static const char* s_shadow = (const char*)-1;
static struct {
    int pending, w, h; uint32_t y, cb, cr, ls_y, ls_c; uint64_t n;
    uint8_t* p[3]; size_t cap;
} s_sh;
static void shadow_compare(void)
{
    if (!s_sh.pending) return;
    s_sh.pending = 0;
    const int w = s_sh.w, h = s_sh.h, cw = (w + 1) / 2, ch = (h + 1) / 2;
    double se[3] = {0, 0, 0}; uint64_t cnt[3] = {0, 0, 0}; int maxd[3] = {0, 0, 0};
    for (int pl = 0; pl < 3; pl++) {
        const int pw = pl ? cw : w, ph = pl ? ch : h;
        const uint32_t base = pl == 0 ? s_sh.y : pl == 1 ? s_sh.cb : s_sh.cr, st = pl ? s_sh.ls_c : s_sh.ls_y;
        for (int r = 0; r < ph; r++)
            for (int x = 0; x < pw; x++) {
                const int d = (int)vm_base[base + (uint32_t)r * st + (uint32_t)x] - (int)s_sh.p[pl][(size_t)r * pw + x];
                se[pl] += (double)d * d; cnt[pl]++; if (d > maxd[pl] || -d > maxd[pl]) maxd[pl] = d < 0 ? -d : d;
            }
    }
    fprintf(stderr, "[cri-shadow] picture %llu %dx%d strides %u/%u: mse Y %.2f Cb %.2f Cr %.2f, max %d %d %d\n",
            (unsigned long long)s_sh.n, w, h, s_sh.ls_y, s_sh.ls_c, se[0] / cnt[0], se[1] / cnt[1], se[2] / cnt[2],
            maxd[0], maxd[1], maxd[2]);
    if (s_sh.n % 50 == 10 && s_sh.n <= 500) {
        char path[512];
        snprintf(path, sizeof path, "%s/pic%05llu_%dx%d_s%u_%u.av", s_shadow, (unsigned long long)s_sh.n, w, h, s_sh.ls_y, s_sh.ls_c);
        FILE* f = fopen(path, "wb");
        if (f) { fwrite(s_sh.p[0], 1, (size_t)w * h, f); fwrite(s_sh.p[1], 1, (size_t)cw * ch, f); fwrite(s_sh.p[2], 1, (size_t)cw * ch, f); fclose(f); }
        /* the SPU's: each plane's whole strided area, raw (its layout is the question) */
        snprintf(path, sizeof path, "%s/pic%05llu_%dx%d_s%u_%u.spu", s_shadow, (unsigned long long)s_sh.n, w, h, s_sh.ls_y, s_sh.ls_c);
        f = fopen(path, "wb");
        if (f) { fwrite(vm_base + s_sh.y, 1, (size_t)s_sh.ls_y * h, f); fwrite(vm_base + s_sh.cb, 1, (size_t)s_sh.ls_c * ch, f);
                 fwrite(vm_base + s_sh.cr, 1, (size_t)s_sh.ls_c * ch, f); fclose(f); }
        fprintf(stderr, "[cri-shadow] picture %llu written (Y 0x%08X Cb 0x%08X Cr 0x%08X)\n", (unsigned long long)s_sh.n, s_sh.y, s_sh.cb, s_sh.cr);
    }
}

static struct cri_stream* stream_for(uint32_t ring)
{
    struct cri_stream* free_s = NULL;
    for (int i = 0; i < CRI_STREAMS; i++) {
        if (s_st[i].c && s_st[i].ring == ring) return &s_st[i];
        if (!s_st[i].c && !free_s) free_s = &s_st[i];
    }
    if (!free_s) {                 /* all taken: reuse the first */
        free_s = &s_st[0];
        avcodec_free_context(&free_s->c); av_frame_free(&free_s->f); av_packet_free(&free_s->p);
    }
    const AVCodec* dec = avcodec_find_decoder(AV_CODEC_ID_MPEG1VIDEO);
    if (!dec) return NULL;
    memset(free_s, 0, sizeof *free_s);
    free_s->c = avcodec_alloc_context3(dec);
    free_s->c->flags |= AV_CODEC_FLAG_LOW_DELAY;   /* each picture out right after its packet (decode order) */
    free_s->c->thread_count = 1;
    if (avcodec_open2(free_s->c, dec, NULL) < 0) { avcodec_free_context(&free_s->c); return NULL; }
    free_s->f = av_frame_alloc(); free_s->p = av_packet_alloc();
    free_s->ring = ring;
    fprintf(stderr, "[cri-native] stream with ring 0x%08X: libavcodec mpeg1video\n", ring);
    return free_s;
}

/* the sequence header's length: 12 bytes, then the intra / non-intra matrices when their flags are set */
static int seq_len(const uint8_t* s)
{
    if (be32(s) != 0x000001B3u) return 0;
    int n = 12;
    if (s[11] & 2) { n += 64; if (s[n - 1] & 1) n += 64; }
    else if (s[11] & 1) n += 64;
    return n;
}

static int decode_picture(spu_context* c, uint32_t total)
{
    const uint8_t* ls = SPU_LS_BASE(c);
    const uint8_t* d = ls + 0x29280u;
    /* (2026-12-19) the descriptor holds three plane sets (Cb, Cr, Y, chroma stride << 16 | luma stride): words 2-5 the
     * forward reference, 6-9 the backward reference, 10-13 the picture being decoded -- the output (for I and P the
     * same buffers as 6-9, the new reference). Writing to words 2-4 overwrote the forward reference and left the
     * displayed buffer stale: old pictures came back every few frames. */
    const uint32_t table = be32(d + 4), cb = be32(d + 40), cr = be32(d + 44), y = be32(d + 48), strides = be32(d + 52);
    { static int dn = -1; static uint64_t dk; if (dn < 0) { const char* e = getenv("DS_CRI_DESC"); dn = e ? atoi(e) : 0; }   /* DS_CRI_DESC=<n>: the descriptor of n pictures */
      const uint64_t k2 = (uint64_t)be32(vm_base + table + 0x280u + 4u) << 32 | y;
      if (dn > 0 && k2 != dk) { dk = k2; dn--;
          fprintf(stderr, "[cri-desc] total %u:", total); for (int k = 0; k < 20; k++) fprintf(stderr, " %08X", be32(d + 4 * k)); fprintf(stderr, "\n"); } }
    const uint32_t ls_y = strides & 0xFFFFu, ls_c = strides >> 16;
    /* slice 0's entry: word 0 its offset in the picture (0), then the stream from it as two segments --
     * (word 1 address, word 2 length) up to the ring's end, (word 3, word 4) from the ring's start after
     * the wrap (length 0 when the data did not wrap); 0x030C8 walks them the same way */
    const uint8_t* e = vm_base + table + 0x280u;
    const uint32_t a1 = be32(e + 4), n1 = be32(e + 8), a2 = be32(e + 12), n2 = be32(e + 16);
    if (!total || total > 256 || !n1) return 0;
    const uint64_t key = (uint64_t)a1 << 32 | y;
    if (key == s_last_key) return 1;                        /* the other SPU's claim: done already */
    #define SEG(o) ((o) < n1 ? vm_base + a1 + (o) : vm_base + a2 + ((o) - n1))
    /* the picture's end: after the last slice (its offset, word 0), the next start code that is not a
     * slice's (00 00 01 01..AF) */
    const uint32_t lrel = be32(e + 128u * (total - 1));
    const uint32_t avail = n1 + n2;
    uint32_t size = 0;
    for (uint32_t k = lrel + 4; k + 3 < avail; k++)
        if (!*SEG(k) && !*SEG(k + 1) && *SEG(k + 2) == 1 && (*SEG(k + 3) == 0 || *SEG(k + 3) > 0xAF)) { size = k; break; }
    if (!size) size = avail;                                 /* the data ends with the picture */
    /* the picture header: the CRI demuxer copies the stream's headers for this picture into the block at
     * LS 0x2D400 (sequence header, GOP, picture header), and the ring may not hold it at all (~2% of the
     * pictures: their slices follow the previous picture's). The last picture start code of the block
     * whose temporal reference is the picture's (its info block, descriptor word 14: word 5) is it. */
    const uint8_t* blk = ls + 0x2D400u;
    const uint32_t info = be32(d + 56), tr_want = be32(vm_base + info + 20);
    int hoff = -1, hlen = 0;
    for (int k = 0; k + 8 <= 1152; k++) {
        const uint8_t* q = blk + k;
        if (q[0] || q[1] || q[2] != 1 || q[3] != 0) continue;
        const uint32_t tr = (uint32_t)q[4] << 2 | q[5] >> 6, pt = (q[5] >> 3) & 7u;
        if (pt < 1 || pt > 3 || tr != tr_want) continue;
        hoff = k;
    }
    if (hoff >= 0) {
        hlen = 4;
        while (hoff + hlen + 3 <= 1152 && !(blk[hoff + hlen] == 0 && blk[hoff + hlen + 1] == 0 && blk[hoff + hlen + 2] == 1)) hlen++;
    }
    uint32_t back = 0;                                       /* else: the header in the ring, just before slice 0 */
    if (hoff < 0)
        for (uint32_t k = 4; k <= 32768; k++) {
            const uint8_t* q = vm_base + a1 - k;
            if (q[0] || q[1] || q[2] != 1) continue;
            if (q[3] == 0) { back = k; break; }
            if (q[3] >= 0x01 && q[3] <= 0xAF) break;
        }
    struct cri_stream* st = stream_for(table);
    if (!st) return 0;
    s_last_key = key;
    const int sl = seq_len(ls + 0x2D400u);
    const size_t need = (size_t)sl + 1152u + (size_t)hlen + back + size + AV_INPUT_BUFFER_PADDING_SIZE;   /* + the user data after the sequence header */
    if (need > s_buf_cap) { free(s_buf); s_buf_cap = need * 2; s_buf = (uint8_t*)malloc(s_buf_cap); if (!s_buf) { s_buf_cap = 0; return 0; } }
    size_t n = 0;
    if (sl && (sl != st->seq_len || memcmp(st->seq, ls + 0x2D400u, (size_t)sl))) {   /* a new sequence header: send it first */
        memcpy(s_buf, ls + 0x2D400u, (size_t)sl); n = (size_t)sl;
        if ((size_t)sl <= sizeof st->seq) { memcpy(st->seq, ls + 0x2D400u, (size_t)sl); st->seq_len = sl; }
        /* (2026-12-18) the user data after the sequence header goes too: the TMPGEnc movies carry "TMPGEXS"
         * there (their non-standard intra DC precision, "IDCPREC"), which libavcodec needs to decode them --
         * without it every block's DC is off (white, posterized pictures); the CRI decoder knows it already */
        int ud = 0;
        for (int k = sl; k + 4 <= 1152 && blk[k] == 0 && blk[k + 1] == 0 && blk[k + 2] == 1 && blk[k + 3] == 0xB2;) {
            int e = k + 4;
            while (e + 3 <= 1152 && !(blk[e] == 0 && blk[e + 1] == 0 && blk[e + 2] == 1)) e++;
            if (e + 3 > 1152) break;
            memcpy(s_buf + n, blk + k, (size_t)(e - k)); n += (size_t)(e - k); ud += e - k;
            k = e;
        }
        { static int logged; if (logged++ < 8) {
            int tm = 0; for (int k = 0; k + 7 <= 1152; k++) if (!memcmp(blk + k, "TMPGEXS", 7)) { tm = k; break; }
            fprintf(stderr, "[cri-native] sequence header %d bytes + %d bytes of user data (TMPGEXS in the block at %d); block starts:",
                    sl, ud, tm);
            for (int k = 0; k + 4 <= 1152; k++) if (blk[k] == 0 && blk[k + 1] == 0 && blk[k + 2] == 1) fprintf(stderr, " %02X@%d", blk[k + 3], k);
            fprintf(stderr, "\n"); } }
    }
    if (hoff >= 0) { memcpy(s_buf + n, blk + hoff, (size_t)hlen); n += (size_t)hlen; }
    else { memcpy(s_buf + n, vm_base + a1 - back, back); n += back; }
    if (size <= n1) memcpy(s_buf + n, vm_base + a1, size);
    else { memcpy(s_buf + n, vm_base + a1, n1); memcpy(s_buf + n + n1, vm_base + a2, size - n1); }
    n += size;
    #undef SEG
    memset(s_buf + n, 0, AV_INPUT_BUFFER_PADDING_SIZE);
    { static FILE* pf = (FILE*)-1; static int pk;      /* DS_CRI_PKT=<file>: the first 400 packets as sent */
      if (pf == (FILE*)-1) { const char* e = getenv("DS_CRI_PKT"); pf = e ? fopen(e, "wb") : NULL; }
      if (pf && pk < 400) { fwrite(s_buf, 1, n, pf); if (++pk == 400) fclose(pf); else fflush(pf); } }
    st->p->data = s_buf; st->p->size = (int)n;
    int got = 0, got_w = 0, got_h = 0;
    if (avcodec_send_packet(st->c, st->p) == 0) {
        while (avcodec_receive_frame(st->c, st->f) == 0) {
            const AVFrame* f = st->f;
            const int w = f->width, h = f->height;
            got_w = w; got_h = h;
            if (s_shadow) {                          /* compare mode: private planes only */
                const size_t need_sh = (size_t)w * h;
                if (need_sh > s_sh.cap) { for (int k = 0; k < 3; k++) { free(s_sh.p[k]); s_sh.p[k] = (uint8_t*)malloc(need_sh); } s_sh.cap = need_sh; }
                for (int r = 0; r < h; r++) memcpy(s_sh.p[0] + (size_t)r * w, f->data[0] + (size_t)r * f->linesize[0], (size_t)w);
                const int cw = (w + 1) / 2;
                for (int r = 0; r < (h + 1) / 2; r++) {
                    memcpy(s_sh.p[1] + (size_t)r * cw, f->data[1] + (size_t)r * f->linesize[1], (size_t)cw);
                    memcpy(s_sh.p[2] + (size_t)r * cw, f->data[2] + (size_t)r * f->linesize[2], (size_t)cw);
                }
                s_sh.w = w; s_sh.h = h; s_sh.y = y; s_sh.cb = cb; s_sh.cr = cr; s_sh.ls_y = ls_y; s_sh.ls_c = ls_c;
                s_sh.n = st->pictures + 1; s_sh.pending = 1;
                got = 1;
                continue;
            }
            for (int r = 0; r < h; r++) memcpy(vm_base + y + (uint32_t)r * ls_y, f->data[0] + (size_t)r * f->linesize[0], (size_t)w);
            for (int r = 0; r < (h + 1) / 2; r++) {
                memcpy(vm_base + cb + (uint32_t)r * ls_c, f->data[1] + (size_t)r * f->linesize[1], (size_t)(w + 1) / 2);
                memcpy(vm_base + cr + (uint32_t)r * ls_c, f->data[2] + (size_t)r * f->linesize[2], (size_t)(w + 1) / 2);
            }
            got = 1;
        }
    }
    st->pictures++;
    { static const char* dd = (const char*)-1; if (dd == (const char*)-1) dd = getenv("DS_CRI_DUMP");   /* DS_CRI_DUMP=<dir>: the planes of pictures 100..2000 every 37 */
      if (dd && got && st->pictures >= 100 && st->pictures <= 2000 && st->pictures % 37 == 0) {
          char path[512]; snprintf(path, sizeof path, "%s/pic%05llu.yuv", dd, (unsigned long long)st->pictures);
          FILE* f = fopen(path, "wb");
          if (f) {
              for (int r = 0; r < got_h; r++) fwrite(vm_base + y + (uint32_t)r * ls_y, 1, (size_t)got_w, f);
              for (int r = 0; r < got_h / 2; r++) fwrite(vm_base + cb + (uint32_t)r * ls_c, 1, (size_t)got_w / 2, f);
              for (int r = 0; r < got_h / 2; r++) fwrite(vm_base + cr + (uint32_t)r * ls_c, 1, (size_t)got_w / 2, f);
              fclose(f); } } }

    if (!got && st->errors++ < 40)
        fprintf(stderr, "[cri-native] picture %llu at 0x%08X (%u bytes, header %s): no frame out\n", (unsigned long long)st->pictures, a1, size, hoff >= 0 ? "from the block" : back ? "from the ring" : "none");
    if ((st->pictures & 1023) == 1)
        fprintf(stderr, "[cri-native] table 0x%08X: %llu pictures decoded natively (%llu without a frame)\n",
                table, (unsigned long long)st->pictures, (unsigned long long)st->errors);
    return 1;
}

/* 0x257D8: atomic fetch-and-increment of the word at r4 (r3 = a local-store line). The slice claim
 * (return to 0x03C70) is taken over; any other use runs as lifted. */
static int cri_claim(spu_context* c)
{
    if ((c->gpr[0]._u32[0] & SPU_LS_MASK) != 0x03C70u) return 0;
    const uint32_t ea = c->gpr[4]._u32[0];
    const uint32_t total = be32(SPU_LS_BASE(c) + 0x2D900u);
    pthread_mutex_lock(&s_mx);
    uint8_t* w = vm_base + ea;
    const uint32_t old = be32(w);
    uint32_t ret;
    if (s_shadow == (const char*)-1) { s_shadow = getenv("DS_CRI_SHADOW"); if (s_shadow && !*s_shadow) s_shadow = NULL; }
    if (s_shadow) {                                  /* compare mode: the SPU keeps every claim */
        if (old == 0) { shadow_compare(); (void)decode_picture(c, total); }
        pthread_mutex_unlock(&s_mx);
        return 0;
    }
    if (old == 0) {
        if (!decode_picture(c, total)) { pthread_mutex_unlock(&s_mx); return 0; }   /* could not: the SPU decodes */
        ret = total;
        wbe32(w, total + 1);
    } else {
        ret = old;
        wbe32(w, old + 1);
    }
    pthread_mutex_unlock(&s_mx);
    c->gpr[3] = spu_link(ret);
    return 1;
}
#endif

/* called by spu_native_entry's first use (spu_channels.c): a constructor alone would be dropped with this
 * object from the static runtime library, which nothing else references */
void cri_native_init(void)
{
    const char* e = getenv("DS_CRI_NATIVE");
    if (e && *e == '0') return;
#if CRI_HAVE_AV
    spu_native_register(10, 0x257D8, cri_claim);
    fprintf(stderr, "[cri-native] CRI movies decoded by libavcodec (DS_CRI_NATIVE=0: off)\n");
#endif
}
