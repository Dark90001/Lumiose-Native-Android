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
#include <string.h>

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

// ---------- The encoder's binds (main+0x18b7a30.., read from the instructions 12-07). A resource entry e ({u8 valid; ...}, 16 bytes) resolves to its object through
//   the game's own lookup on *ctx (main+0x18a4da4 buffers and textures, +0x18a4d4c samplers: called as they are); a buffer object's +0x20 is the NVNbuffer, whose
//   address and size are queries. A stage bit maps to the NVN stage as the game's jump tables (main+0x331339c, +0x33133dc): 1 vertex 0, 2 fragment 1, 4 geometry 2,
//   8 tess control 3, 0x10 tess evaluation 4, 0x20 compute 5, any other 1; the bits are walked from 1 while not above the mask ----------
enum { ZS_BUF_ADDRESS = 0x3f9a4f8, ZS_BUF_SIZE = 0x3f9a520, ZS_TEX_HANDLE = 0x3f9a108, ZS_BIND_VBUF = 0x3f9ac98, ZS_BIND_UBO = 0x3f9aca8, ZS_BIND_SSBO = 0x3f9acd0,
       ZS_BIND_TEX = 0x3f9ace8 };
#define ZA_FN(off, type) ((type)(void *)(g_gr_main + (off)))
static const uint8_t *zae_res(const uint8_t *ctx, const uint8_t *e) { return ZA_FN(0x18a4da4, const uint8_t *(*)(void *, const uint8_t *))(*(void *const *)ctx, e); }
static const uint8_t *zae_smp(const uint8_t *ctx, const uint8_t *e) { return ZA_FN(0x18a4d4c, const uint8_t *(*)(void *, const uint8_t *))(*(void *const *)ctx, e); }
static uint64_t zae_buf_address(void *buf) { return ZA_GFN(ZS_BUF_ADDRESS, uint64_t (*)(void *))(buf); }   // nvnBufferGetAddress
static uint64_t zae_buf_size(void *buf) { return ZA_GFN(ZS_BUF_SIZE, uint64_t (*)(void *))(buf); }         // nvnBufferGetSize
static uint32_t zae_stage(uint32_t bit) {
    switch (bit) { case 1: return 0; case 4: return 2; case 8: return 3; case 0x10: return 4; case 0x20: return 5; default: return 1; }
}
static void zae_buffers(uint8_t *ctx, int storage, uint32_t bits, int32_t slot, const uint8_t *e) {
    if (!e[0]) return;
    void *buf = *(void *const *)(zae_res(ctx, e) + 0x20), *cb = ZAE_CB(ctx);
    for (uint32_t bit = 1; bits && bit && bit <= bits; bit <<= 1) {
        if (!(bits & bit)) continue;
        uint32_t st = zae_stage(bit); uint64_t a = zae_buf_address(buf), n = zae_buf_size(buf);
        grc_buf *g = gr_nvn_put(cb, storage ? GRC_STORAGE_BUFFER : GRC_CONSTANT_BUFFER, sizeof *g);
        if (g) *g = (grc_buf){ slot, (int32_t)st, a, n };
        else ZA_GFN(storage ? ZS_BIND_SSBO : ZS_BIND_UBO, void (*)(void *, uint32_t, int32_t, uint64_t, uint64_t))(cb, st, slot, a, n);
    }
}
// main+0x18b7a30 / +0x18b7b50: a uniform / storage buffer (entry e) for each stage bit
void zae_bind_ubo(uint8_t *ctx, uint32_t bits, int32_t slot, const uint8_t *e) { zae_buffers(ctx, 0, bits, slot, e); }
void zae_bind_ssbo(uint8_t *ctx, uint32_t bits, int32_t slot, const uint8_t *e) { zae_buffers(ctx, 1, bits, slot, e); }
// main+0x18b7df0: a texture with its sampler. The IDs are cached back through tid / sid (negative: not yet; taken when the texture entry is valid: the texture
//   object's +0x88, the sampler object's +0x68); the handle (nvnDeviceGetTextureHandle on *ctx + 0x10) is 0 while either is negative; BindTexture for each stage bit
void zae_bind_texture(uint8_t *ctx, uint32_t bits, int32_t slot, const uint8_t *tex, const uint8_t *smp, int32_t *tid, int32_t *sid) {
    if (tex[0]) {
        if (*tid < 0) { const uint8_t *o = zae_res(ctx, tex); if (o) *tid = *(const int32_t *)(o + 0x88); }
        if (*sid < 0) { const uint8_t *o = zae_smp(ctx, smp); if (o) *sid = *(const int32_t *)(o + 0x68); }
    }
    uint64_t h = 0;
    if (*tid >= 0 && *sid >= 0) h = ZA_GFN(ZS_TEX_HANDLE, uint64_t (*)(const void *, int32_t, int32_t))(*(const uint8_t *const *)ctx + 0x10, *tid, *sid);
    void *cb = ZAE_CB(ctx);
    for (uint32_t bit = 1; bits && bit && bit <= bits; bit <<= 1) {
        if (!(bits & bit)) continue;
        uint32_t st = zae_stage(bit); grc_tex *g = gr_nvn_put(cb, GRC_TEXTURE, sizeof *g);
        if (g) *g = (grc_tex){ slot, (int32_t)st, h };
        else ZA_GFN(ZS_BIND_TEX, void (*)(void *, uint32_t, int32_t, uint64_t))(cb, st, slot, h);
    }
}
// main+0x18b786c: vertex buffer idx (entry e), against the encoder's cache of each slot (ctx + 0x210 + 16 x idx, a copy of the entry): the same valid entry (its +8)
//   binds nothing; a valid entry where the cache was invalid or held another binds it; an invalid one only updates a valid cache, an invalid cache with an invalid
//   entry stays as it is. The entry is copied into the cache whenever the cache is updated, as the game does
void zae_bind_vertex_buffer(uint8_t *ctx, uint32_t idx, const uint8_t *e) {
    uint8_t *c = ctx + 0x210 + 16 * (uint64_t)idx;
    if (c[0] && e[0]) { if (*(const uint64_t *)(c + 8) == *(const uint64_t *)(e + 8)) return; }
    else if ((c[0] != 0) ^ (e[0] == 0)) return;
    else if (!e[0]) { memcpy(c, e, 16); return; }
    void *buf = *(void *const *)(zae_res(ctx, e) + 0x20), *cb = ZAE_CB(ctx);
    uint64_t a = zae_buf_address(buf), n = zae_buf_size(buf);
    grc_vbuf *g = idx < 16 ? gr_nvn_put(cb, GRC_VERTEX_BUFFER, sizeof *g) : NULL;
    if (g) *g = (grc_vbuf){ (int32_t)idx, 0, a, n };
    else ZA_GFN(ZS_BIND_VBUF, void (*)(void *, int32_t, uint64_t, uint64_t))(cb, (int32_t)idx, a, n);
    memcpy(c, e, 16);
}
