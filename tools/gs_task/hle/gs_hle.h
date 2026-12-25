/* gs_hle.h -- the gs_task (spu_0003) command interpreter, native: the HLE of the task's behaviour
 * (tools/gs_task: gsoracle.py's command types), validated byte for byte against the oracle by hle_test.c.
 * Guest memory is big-endian at mem + ea. Float math goes through the engine's SPU helpers and runs
 * with the SPU's MXCSR (round toward zero, flush-to-zero, DAZ), so the bits are the lifted code's. */
#pragma once
#include <stdint.h>
#include "gs_state.h"

struct spu_context;
typedef struct gs_hle {
    uint8_t* mem;                 /* guest memory base (vm_base) */
    uint32_t vp_inputs;           /* the vertex program's input mask (the last type 16's word 4) */
    /* the task's state: plain variables (gs_state.h), shared by every copy of this struct */
    gs_state* st;
    /* a private SPU context for the two translated texture-animation leaves of type 3 (leaf_*.c): ls is its
     * local store, a scratch (in this harness also where the task's own code runs) */
    struct spu_context* sctx;
    uint8_t* ls;
    /* where the commands' output goes: guest memory at ea (the harness: a copy; the engine: the SPU's PUT
     * protocol -- coherence, the RSX hook). NULL = a plain copy into mem. */
    void (*put)(struct gs_hle* h, uint32_t ea, const void* src, uint32_t n);
    void* put_user;
    /* the type 5 ring: NULL = this HLE's own (the harness); else the task's allocator in its local store */
    uint32_t (*ring_alloc)(struct gs_hle* h, uint32_t size, uint32_t* io_arg);
} gs_hle;

/* ls_image: the task's local store at load time (its ELF's loadable segments), 256 KB */
int gs_hle_init(gs_hle* h, uint8_t* mem, const uint8_t* ls_image);
int gs_hle_workers(const gs_hle* h);   /* workers still running in the private task (0 = all done) */

/* one 32-byte command (as in the ring, big-endian); 1 = handled, 0 = type not implemented */
int gs_hle_cmd(gs_hle* h, const uint8_t* cmd);

/* hle_test's A/B mode (not in the engine): the guest writes of a command with their old bytes, so a run can
 * be undone and the other one compared with it */
#define GS_WLOG_RECS 4096
#define GS_WLOG_BYTES (8u << 20)
typedef struct { int on, overflow; uint32_t nrec, nb; struct { uint32_t ea, n, off; } rec[GS_WLOG_RECS]; uint8_t b[GS_WLOG_BYTES]; } gs_wlog;
extern gs_wlog g_gs_wlog;
extern int g_gs_force_generic;
extern int g_gs_t3_leaves;
void gs_wlog_undo(gs_hle* h);
void gs_wlog_redo(gs_hle* h, const gs_wlog* L);
int gs_hle_drain(gs_hle* h);   /* hle_test: run the workers left running; returns how many are left */
