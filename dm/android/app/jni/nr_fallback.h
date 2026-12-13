// The older engine after the native renderer lost the GPU (tests: dm/android/app/jni/tests/t_nr_fallback.c). On Arm's own Mali driver a native-renderer run can end
// in a lost device well after 30 s of play (#146: a Mali-G615 MC2 on r44p1, about 40 s in at every start), where boot_state, gone once a start played 30 s, saw
// nothing and safe_start never moved. Here:
//   nr_fallback_lost   the native renderer lost the device (nr_core.c nr_device_lost, before it ends the run): one more such start in <files>/nr_lost, kept for
//                      this driver and app version like safe_start's level; only on the phone's own driver and a Mali / Immortalis GPU
//   nr_fallback_good   a run played 10 minutes without that: the count starts over (unless the switch is already made)
//   nr_fallback        at start, after env.txt and before the native renderer becomes the default: from NRF_AT such starts on, DM_RENDERER=old (the NVN->Vulkan
//                      engine), unless the player set DM_RENDERER in env.txt. An update or another driver starts over with the native renderer
// Returns 1 from nr_fallback_lost when this loss made the switch (the caller tells the player), and from nr_fallback when this start uses the older engine.
#pragma once
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>

#define NRF_AT 2
static void nrf_key(char *k, size_t n) {
    const char *drv = getenv("DM_VK_DRIVER"), *ver = getenv("DM_APP_VERSION");
    snprintf(k, n, "%s|%s", drv && *drv ? drv : "stock", ver ? ver : "?");
}
static int nrf_count(const char *files, int *other) {   // the starts counted for this driver and version; *other: the file was for another one
    char p[1200], line[64] = "", had[512] = "", key[512]; snprintf(p, sizeof p, "%s/nr_lost", files); nrf_key(key, sizeof key); *other = 0;
    FILE *f = fopen(p, "r"); if (!f) return 0;
    int n = 0; if (fgets(line, sizeof line, f)) n = atoi(line); if (fgets(had, sizeof had, f)) had[strcspn(had, "\r\n")] = 0; fclose(f);
    if (strcmp(had, key)) { *other = 1; return 0; }
    return n < 0 ? 0 : n;
}
static int nrf_applies(const char *files) {   // the phone's own driver on a Mali / Immortalis (gpu.txt, boot_guard_main)
    const char *drv = getenv("DM_VK_DRIVER"); if (drv && *drv) return 0;
    char p[1200], gpu[256] = ""; snprintf(p, sizeof p, "%s/gpu.txt", files); FILE *f = fopen(p, "r"); if (f) { if (!fgets(gpu, sizeof gpu, f)) gpu[0] = 0; fclose(f); }
    return strcasestr(gpu, "mali") != NULL || strcasestr(gpu, "immortalis") != NULL;
}
static int nr_fallback_lost(const char *files) {
#ifdef DM_NATIVE_ONLY
    (void)files; return 0;   // (a build without the older engine: nothing to fall back to)
#endif
    if (!nrf_applies(files)) return 0;
    int other, n = nrf_count(files, &other) + 1; char p[1200], key[512]; snprintf(p, sizeof p, "%s/nr_lost", files); nrf_key(key, sizeof key);
    FILE *f = fopen(p, "w"); if (!f) return 0; fprintf(f, "%d\n%s\n", n, key); fclose(f);
    fprintf(stderr, "boot: the native renderer lost the GPU on this phone's own Mali driver (%d start%s so far%s)\n", n, n == 1 ? "" : "s",
            n == NRF_AT ? ": the next start uses the older engine" : n > NRF_AT ? "" : "; at 2 the older engine takes over");
    return n == NRF_AT;
}
// A run that crashed in the driver while the native renderer made a pipeline (nr_shader.c nr_crash_pipeline_note leaves <files>/nr_compiler_crash): the skip list
//   leaves that pipeline out next time, but Arm's compiler can crash on the next one at the next start (Arceus #192, Mali-G925 r49p1; #187 / #190 / #193), so such a
//   start also counts as a lost GPU: from the second one on, the older engine. Called at start, before nr_fallback. Returns 1 when this made the switch
static int nr_fallback_compiler(const char *files) {
    char p[1200]; snprintf(p, sizeof p, "%s/nr_compiler_crash", files);
    if (access(p, F_OK)) return 0;
    unlink(p);
#ifdef DM_NATIVE_ONLY
    return 0;
#endif
    if (!nrf_applies(files)) return 0;
    fprintf(stderr, "boot: the last run crashed in the GPU driver's shader compiler while the native renderer made a pipeline: counted with lost GPUs\n");
    return nr_fallback_lost(files);
}
static void nr_fallback_good(const char *files) {
    int other, n = nrf_count(files, &other); if (n <= 0 || n >= NRF_AT) return;
    char p[1200]; snprintf(p, sizeof p, "%s/nr_lost", files); unlink(p);
    fprintf(stderr, "boot: 10 min of play without a lost GPU: the native renderer's count starts over\n");
}
// The native renderer found no way to give the GPU the game's memory pools (nr_core.c nr_pool_add: no host-pointer import, and the driver's exported memory
//   cannot be mapped over them): Galar #431 / #441, a PowerVR BXM-8-256 (MediaTek, Vulkan 1.1): the 216 MB pool "not backed", then a crash in the driver's
//   own allocator from vkCreateGraphicsPipelines at every start. The older engine copies pools into GPU memory itself and needs neither route. One such start
//   is enough (it is what the driver offers, not luck): <files>/nr_nopool, kept for this driver and app version, makes the next start use the older engine
static int nr_fallback_nopool(const char *files) {   // 1 = written now (the caller tells the player)
#ifdef DM_NATIVE_ONLY
    (void)files; return 0;
#endif
    char p[1200], key[512], had[512] = ""; snprintf(p, sizeof p, "%s/nr_nopool", files); nrf_key(key, sizeof key);
    FILE *f = fopen(p, "r"); if (f) { if (!fgets(had, sizeof had, f)) had[0] = 0; fclose(f); had[strcspn(had, "\r\n")] = 0; if (!strcmp(had, key)) return 0; }
    f = fopen(p, "w"); if (!f) return 0; fprintf(f, "%s\n", key); fclose(f);
    fprintf(stderr, "boot: the native renderer cannot give this GPU the game's memory: the next start uses the older engine\n");
    return 1;
}
static int nrf_nopool(const char *files) {   // at start: 1 = the marker is for this driver and version (a stale one is removed)
    char p[1200], key[512], had[512] = ""; snprintf(p, sizeof p, "%s/nr_nopool", files); nrf_key(key, sizeof key);
    FILE *f = fopen(p, "r"); if (!f) return 0; if (!fgets(had, sizeof had, f)) had[0] = 0; fclose(f); had[strcspn(had, "\r\n")] = 0;
    if (strcmp(had, key)) { unlink(p); fprintf(stderr, "boot: the no-pool-route fallback was for another driver or app version: the native renderer again\n"); return 0; }
    return 1;
}
static int nr_fallback(const char *files) {
#ifdef DM_NATIVE_ONLY
    (void)files; return 0;
#endif
    if (nrf_nopool(files)) {
        const char *rr = getenv("DM_RENDERER");
        if (rr && *rr) { fprintf(stderr, "boot: the native renderer could not back the game's memory on this driver, but env.txt sets DM_RENDERER=%s: kept\n", rr); return 0; }
        setenv("DM_RENDERER", "old", 1); setenv("DM_NR_FALLBACK", "2", 1);
        fprintf(stderr, "boot: the native renderer could not give this GPU the game's memory at the last start: the older engine draws this version (DM_RENDERER=native in env.txt, a driver package or an update tries the native renderer again)\n");
        return 1; }
    int other, n = nrf_count(files, &other); char p[1200]; snprintf(p, sizeof p, "%s/nr_lost", files);
    if (other) { unlink(p); fprintf(stderr, "boot: the older-engine fallback was for another driver or app version: the native renderer again\n"); return 0; }
    if (n < NRF_AT) return 0;
    const char *rr = getenv("DM_RENDERER");
    if (rr && *rr) { fprintf(stderr, "boot: the native renderer lost the GPU at %d starts, but env.txt sets DM_RENDERER=%s: kept\n", n, rr); return 0; }
    setenv("DM_RENDERER", "old", 1); setenv("DM_NR_FALLBACK", "1", 1);
    // and the older engine's Vulkan 1.1 floor (nvn_vk.c DM_VK_BASELINE: render passes, draw state in each pipeline): Galar #438, a Mali-G615 MC6 on r44p1 moved
    //   here by this fallback showed a black screen until the player turned on Old-driver mode, which drew it. The player's own choice in env.txt wins
    { const char *bl = getenv("DM_VK_BASELINE"); if (!bl || !*bl) { setenv("DM_VK_BASELINE", "1", 1); fprintf(stderr, "boot: the older engine at its Vulkan 1.1 floor (DM_VK_BASELINE=1, Old-driver mode), as Mali needs it there (#438)\n"); } }
    fprintf(stderr, "boot: the native renderer lost the GPU at %d starts on this phone's own Mali driver: the older engine draws this version (DM_RENDERER=native in env.txt, a driver package or an update tries the native renderer again)\n", n);
    return 1;
}
