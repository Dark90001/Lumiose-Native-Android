// The game renderer for Legends: Z-A 2.0.2: Game Freak's engine encoder (the descendant of Scarlet / Violet's draw executor main+0xb51ef8). Z-A's executor
//   (main+0x17fe6c0) no longer calls NVN itself: it reads the draw (+0xec compute, +0xe0.. its groups; +0x54 the primitive, +0x48 the index buffer reference, +0x60 count,
//   +0x64 instances, +0x68 first vertex (indexed: base vertex), +0x6c first index, +0x70 base instance; +0x78.. indirect, +0xa8.. counters) and tail-calls one encoder method a
//   draw, each a single NVN call through Game Freak's direct table (main+0x3f99..: the slot holds the function). The encoder ctx is Scarlet's draw context with its
//   fields 0x38 on: +0x28 the NVNcommandBuffer, +0x3b0 the current NVN primitive, +0x318 the index buffer's entry (cached), +0x310 the index size, +0x328 the NVN index
//   type, +0x330 the index buffer's GPU address (set by main+0x18b7954, left to the game: its only NVN use is nvnBufferGetAddress, a query). Read from the
//   instructions (12-07). One host function a method for both stages: gr's command when the command buffer records into a gr list (DM_GR=2), else the NVN call the
//   game made. Z-A's own addresses here: ZA_GFN, not GR_GFN (which translates Scarlet's)
#include "gr.h"
#include "gr_cl.h"
#include <stdint.h>

void *gr_nvn_put(void *cb, uint16_t op, uint32_t payload);

#define ZA_GFN(slot, type) ((type)(*(void *const *)(void *)(g_gr_main + (slot))))
#define ZAE_CB(ctx) (*(void **)((uint8_t *)(ctx) + 0x28))
#define ZAE_PRIM(ctx) (*(const uint32_t *)((const uint8_t *)(ctx) + 0x3b0))
#define ZAE_ITYPE(ctx) (*(const uint32_t *)((const uint8_t *)(ctx) + 0x328))
#define ZAE_ISIZE(ctx) (*(const uint32_t *)((const uint8_t *)(ctx) + 0x310))
#define ZAE_IADDR(ctx) (*(const uint64_t *)((const uint8_t *)(ctx) + 0x330))
enum {   // Game Freak's direct table (gr_za_slots.inc "gf")
    ZS_DRAW_ARRAYS = 0x3f9ad60, ZS_DRAW_ELEM = 0x3f9ad68, ZS_DRAW_ELEM_BV = 0x3f9ad70, ZS_DRAW_ARRAYS_INST = 0x3f9ad78, ZS_DRAW_ELEM_INST = 0x3f9ad80,
    ZS_DISPATCH = 0x3f9adc8,
};

// main+0x18b9ac4 Dispatch(x, y, z)
void zae_dispatch(uint8_t *ctx, int32_t x, int32_t y, int32_t z) {
    void *cb = ZAE_CB(ctx); grc_dispatch *g = gr_nvn_put(cb, GRC_DISPATCH, sizeof *g);
    if (g) *g = (grc_dispatch){ x, y, z };
    else ZA_GFN(ZS_DISPATCH, void (*)(void *, int32_t, int32_t, int32_t))(cb, x, y, z);   // nvnCommandBufferDispatchCompute
}
// main+0x18b9544 DrawArrays(count, first)
void zae_draw_arrays(uint8_t *ctx, int32_t count, int32_t first) {
    void *cb = ZAE_CB(ctx); uint32_t p = ZAE_PRIM(ctx); grc_draw *g = gr_nvn_put(cb, GRC_DRAW, sizeof *g);
    if (g) *g = (grc_draw){ (int32_t)p, count, first, 1, 0 };
    else ZA_GFN(ZS_DRAW_ARRAYS, void (*)(void *, uint32_t, int32_t, int32_t))(cb, p, first, count);
}
// main+0x18b9564 DrawArraysInstanced(count, instances, first, base instance)
void zae_draw_arrays_instanced(uint8_t *ctx, int32_t count, int32_t inst, int32_t first, int32_t base_inst) {
    void *cb = ZAE_CB(ctx); uint32_t p = ZAE_PRIM(ctx); grc_draw *g = gr_nvn_put(cb, GRC_DRAW, sizeof *g);
    if (g) *g = (grc_draw){ (int32_t)p, count, first, inst, base_inst };
    else ZA_GFN(ZS_DRAW_ARRAYS_INST, void (*)(void *, uint32_t, int32_t, int32_t, int32_t, int32_t))(cb, p, first, count, base_inst, inst);
}
// main+0x18b9590 DrawElements(count, first index, base vertex): the index buffer's address + size x first index; BaseVertex only with a base vertex, as the game
void zae_draw_elements(uint8_t *ctx, int32_t count, uint32_t first_index, int32_t base_vertex) {
    void *cb = ZAE_CB(ctx); uint32_t p = ZAE_PRIM(ctx), t = ZAE_ITYPE(ctx); uint64_t a = ZAE_IADDR(ctx) + (uint64_t)ZAE_ISIZE(ctx) * first_index;
    grc_draw_indexed *g = gr_nvn_put(cb, GRC_DRAW_INDEXED, sizeof *g);
    if (g) *g = (grc_draw_indexed){ (int32_t)p, (int32_t)t, count, base_vertex, 1, 0, a };
    else if (base_vertex) ZA_GFN(ZS_DRAW_ELEM_BV, void (*)(void *, uint32_t, uint32_t, int32_t, uint64_t, int32_t))(cb, p, t, count, a, base_vertex);
    else ZA_GFN(ZS_DRAW_ELEM, void (*)(void *, uint32_t, uint32_t, int32_t, uint64_t))(cb, p, t, count, a);
}
// main+0x18b95dc DrawElementsInstanced(count, instances, first index, base vertex, base instance)
void zae_draw_elements_instanced(uint8_t *ctx, int32_t count, int32_t inst, uint32_t first_index, int32_t base_vertex, int32_t base_inst) {
    void *cb = ZAE_CB(ctx); uint32_t p = ZAE_PRIM(ctx), t = ZAE_ITYPE(ctx); uint64_t a = ZAE_IADDR(ctx) + (uint64_t)ZAE_ISIZE(ctx) * first_index;
    grc_draw_indexed *g = gr_nvn_put(cb, GRC_DRAW_INDEXED, sizeof *g);
    if (g) *g = (grc_draw_indexed){ (int32_t)p, (int32_t)t, count, base_vertex, inst, base_inst, a };
    else ZA_GFN(ZS_DRAW_ELEM_INST, void (*)(void *, uint32_t, uint32_t, int32_t, uint64_t, int32_t, int32_t, int32_t))(cb, p, t, count, a, base_vertex, base_inst, inst);
}
