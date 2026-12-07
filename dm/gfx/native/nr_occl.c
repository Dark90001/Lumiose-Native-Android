// nr_occl.c: the game's occlusion tests answered for real (DM_NR_OCCL=1; off by default until measured on phones).
//
// Why: Scarlet / Violet test the visibility of objects with a box drawn between an NVN counter reset and a SAMPLES_PASSED counter report (Game Freak's draw
//   executor main+0xb51ef8, its counter path: one box per listed instance, 503 boxes in the field3 golden, 38 % of the frame's draws). The renderer reported every
//   such count as 0xffff (nr_core.c sub_done: "visible"), so the engine's own occlusion culling never hid anything: every object behind terrain or a building
//   was drawn. Here the box's draw is wrapped in a Vulkan occlusion query and the report gets the samples that passed.
//
// How: gr_exec.c sees the counter reset (SAMPLES_PASSED) and arms (nr_occl_arm); gr_vk.c's next draw that reaches the driver is wrapped in begin / end query on
//   the command buffer it is recorded into (a secondary or the submission's own: a query begun and ended in one command buffer needs no inheritance, and nr_mt.c
//   never sees secondaries); gr_exec.c's report then takes that query (nr_occl_report) instead of nr_report_counter. The submission's pool is reset when it begins
//   (nr_occl_sub_begin, through nrv so nr_mt.c records it in its first chunk); at completion (nr_core.c sub_done, mode 4) all results are read with one call.
//   Queries are not precise unless DM_NR_OCCL_PRECISE=1: the game only asks zero or not (its reader, main+0x2ce864c), so any non-zero answer reports visible;
//   a precise count is scaled back to the game's resolution (the draw ran with gr's resolution scale).
//   Anything not available (no pool, too many tests, a result not written) reports 0xffff, as before.
#include "nr.h"
#include <stdlib.h>
#include <string.h>

enum { OQ_PER = 2048 };   // tests per submission (the field3 frame: 503)
static struct { nr_sub *s; VkQueryPool p; uint32_t n; float scale[OQ_PER]; uint64_t got[OQ_PER][2]; int fetched; } Q[8];
static int g_armed;                 // a SAMPLES_PASSED reset seen: the next draw is a test
static uint32_t g_last;             // the query (+1) the last test's draw used, waiting for its report
static int g_precise = -1;
static uint64_t g_tests, g_hidden, g_fallback;
static int g_got_any(const uint64_t *g) { return g[0] != 0; }

int nr_occl_on(void) {
    static int v = -1;
    if (v < 0) { const char *e = getenv("DM_NR_OCCL"); v = e && *e == '1'; if (v) NLOG("occlusion tests answered by the GPU (DM_NR_OCCL=1)"); }
    return v;
}
static int slot_of(nr_sub *s, int make) {
    for (int i = 0; i < 8; i++) if (Q[i].s == s) return i;
    if (!make) return -1;
    for (int i = 0; i < 8; i++) if (!Q[i].s) {
        VkQueryPoolCreateInfo qi = { .sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO, .queryType = VK_QUERY_TYPE_OCCLUSION, .queryCount = OQ_PER };
        if (nrv.vkCreateQueryPool(N.dev, &qi, NULL, &Q[i].p) != VK_SUCCESS) { Q[i].p = VK_NULL_HANDLE; NRED_ONCE(260, "occlusion query pool not made: tests report visible"); }
        Q[i].s = s; return i; }
    return -1;
}
// the submission begins: its pool reset (outside any pass, first in its command buffer)
void nr_occl_sub_begin(nr_sub *s) {
    if (!nr_occl_on()) return;
    int i = slot_of(s, 1); if (i < 0 || !Q[i].p) return;
    nrv.vkCmdResetQueryPool(s->cb, Q[i].p, 0, OQ_PER); Q[i].n = 0; Q[i].fetched = 0;
    g_armed = 0; g_last = 0;
}
// a draw recorded into a kept secondary (gr_exec.c draw_in): no query there, its report says visible
void nr_occl_disarm(void) { g_armed = 0; g_last = 0; }
// a counter reset of SAMPLES_PASSED (gr_exec.c OP_RESET_COUNTER)
void nr_occl_arm(uint64_t type) { if (nr_occl_on() && type == NVN_COUNTER_TYPE_SAMPLES_PASSED) { g_armed = 1; g_last = 0; } }
// in gr_vk.c just before a draw reaches the driver: begin the test's query when armed; returns the query + 1 (0: none)
uint32_t nr_occl_draw_begin(VkCommandBuffer cb, float scale) {
    if (!g_armed) return 0;
    g_armed = 0;
    nr_sub *s = g_nr_sub; int i = s ? slot_of(s, 0) : -1;
    if (i < 0 || !Q[i].p || Q[i].n >= OQ_PER) return 0;
    if (g_precise < 0) { VkPhysicalDeviceFeatures f; memset(&f, 0, sizeof f); nrv.vkGetPhysicalDeviceFeatures(N.pd, &f); g_precise = f.occlusionQueryPrecise && getenv("DM_NR_OCCL_PRECISE") && *getenv("DM_NR_OCCL_PRECISE") == '1'; }   // (precise counts only on request: the game reads zero / non-zero only, main+0x2ce864c; on the S25+ the precise queries cost +0.7 ms GPU, 12-07)
    uint32_t q = Q[i].n++; Q[i].scale[q] = scale > 0 ? scale : 1.0f;
    nrv.vkCmdBeginQuery(cb, Q[i].p, q, g_precise ? VK_QUERY_CONTROL_PRECISE_BIT : 0);
    return q + 1;
}
void nr_occl_draw_end(VkCommandBuffer cb, uint32_t q1) {
    if (!q1) return;
    nr_sub *s = g_nr_sub; int i = s ? slot_of(s, 0) : -1; if (i < 0) return;
    nrv.vkCmdEndQuery(cb, Q[i].p, q1 - 1); g_last = q1;
}
// a SAMPLES_PASSED report (gr_exec.c OP_REPORT_COUNTER): 1 = taken (its result written at completion), 0 = the usual path
int nr_occl_report(uint64_t type, void *addr) {
    if (!nr_occl_on() || type != NVN_COUNTER_TYPE_SAMPLES_PASSED) return 0;
    g_armed = 0;
    uint32_t q1 = g_last; g_last = 0;
    if (!q1) { g_fallback++; return 0; }   // (its draw was left out or never reached the driver: visible, as before)
    nr_cpu_write_at_end(addr, 4, q1);
    return 1;
}
// at completion (nr_core.c sub_done, mode 4): the count and the time written as NVN's 16-byte report
void nr_occl_write(nr_sub *s, void *ptr, uint32_t q1, uint64_t t) {
    uint64_t r[2] = { 0xffffu, t };
    int i = slot_of(s, 0);
    if (i >= 0 && Q[i].p && q1 && q1 <= Q[i].n) {
        if (!Q[i].fetched) {
            Q[i].fetched = 1;
            VkResult e = nrv.vkGetQueryPoolResults(N.dev, Q[i].p, 0, Q[i].n, sizeof Q[i].got[0] * Q[i].n, Q[i].got, sizeof Q[i].got[0],
                                                   VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT);
            if (e != VK_SUCCESS && e != VK_NOT_READY) memset(Q[i].got, 0, sizeof Q[i].got[0] * Q[i].n);
        }
        const uint64_t *g = Q[i].got[q1 - 1];
        // (without precise queries a count is only 0 / non-zero: non-zero reports visible, never a small count a pixel threshold would cull)
        if (g[1]) { double c = (double)g[0] / Q[i].scale[q1 - 1]; r[0] = !g_precise && g_got_any(g) ? 0xffffu : c > 0 && c < 1 ? 1 : (uint64_t)c; g_tests++; g_hidden += r[0] == 0; }
        else g_fallback++;
        static int lg = -1; if (lg < 0) lg = getenv("DM_NR_OCCL_LOG") != NULL;
        if (lg && q1 == Q[i].n) { uint32_t h = 0, v = 0; for (uint32_t k = 0; k < Q[i].n; k++) { if (!Q[i].got[k][1]) continue; if (Q[i].got[k][0]) v++; else h++; }
            NLOG("occlusion tests this submission: %u, %u hidden, %u visible, %u without a result", Q[i].n, h, v, Q[i].n - h - v); }
    } else g_fallback++;
    memcpy(ptr, r, 16);
    if (g_tests && !(g_tests % 20000)) NLOG("occlusion tests: %llu answered, %llu hidden (%.1f %%), %llu reported visible without a result",
        (unsigned long long)g_tests, (unsigned long long)g_hidden, 100.0 * (double)g_hidden / (double)g_tests, (unsigned long long)g_fallback);
}
void nr_occl_stats(uint64_t *tests, uint64_t *hidden, uint64_t *fallback) { *tests = g_tests; *hidden = g_hidden; *fallback = g_fallback; }
