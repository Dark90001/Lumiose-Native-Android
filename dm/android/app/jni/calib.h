// Performance calibration (menu: Calibrate performance): the phone measured in its own play, in place of the chip's profile guessing it.
//   The engine's timing windows (nvn_frame.c tsummary, every 300 frames: about 10 s at 30 fps) hand over their 90th percentiles of the game's own CPU work, the
//   GPU's time and the frame time (android_main.c dm_calib_window). A window is left out when a loading screen showed in it (nativeLoading), when the phone was
//   hot (thermal status severe or worse: a hot phone's numbers are not its own) or when it had no numbers; the first one after the request is left out too (it
//   began before). The GPU time is taken back to the full 3D scale (time over scale squared: the automatic resolution may have stepped down, and a GPU's work
//   is mostly per pixel; it over-counts what does not scale, so the guess errs towards the lighter tier).
//   After CAL_NEED windows (about 90 s of play) the medians of the windows' numbers decide, against 33.3 ms (the locked 30 every tier has to hold):
//     the GPU over 85 % of it: a lighter tier (two steps over 140 %); under 50 % with the CPU under 70 %: a heavier one; else the tier stays.
//     the frame rate it would hold (both CPU and GPU under 80 % of the frame): 60, 40 or 30 (a note for the player: the frame rate stays their own setting).
//   No GPU times (Mali drivers without timestamps): the frame time stands in, and only a lighter tier can come of it (a frame held to its 33 ms shows no room).
//   The result (calibration.txt in the app's files: the GPU and driver it was measured on, the tier, the numbers) sets the quality tier at the next start
//   (quality_tier.h, DM_QUALITY_TIER) unless the player chose a Graphics level or a tier. Test: tests/t_calib.c
#ifndef CALIB_H
#define CALIB_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { CAL_NEED = 9, CAL_MAX = 16 };
struct calib { int n, skipped, warm; double cpu[CAL_MAX], gpu[CAL_MAX], frame[CAL_MAX]; };
struct cal_res { int tier, fps, gpu_known, cpu_bound; double cpu, gpu, frame; };

// one window: 90th percentiles in ms (gpu < 0: no GPU times), the 3D scale it ran at (0 < scale <= 1), whether a load showed and the thermal status
// (0 none .. 6 shutdown, < 0 unknown). Returns 1 once enough windows are in
static int cal_add(struct calib *c, double cpu, double gpu, double frame, double scale, int loading, int thermal) {
    if (c->warm) { c->warm = 0; c->skipped++; return 0; }
    if (loading || thermal >= 3 || cpu <= 0 || frame <= 0) { c->skipped++; return 0; }
    if (c->n >= CAL_MAX) return 1;
    if (gpu > 0 && scale > 0.2 && scale < 1) gpu /= scale * scale;
    c->cpu[c->n] = cpu; c->gpu[c->n] = gpu > 0 ? gpu : -1; c->frame[c->n] = frame; c->n++;
    return c->n >= CAL_NEED;
}
static int cal_dcmp(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }
static double cal_median(const double *v, int n) {
    double s[CAL_MAX]; int k = 0; for (int i = 0; i < n; i++) if (v[i] > 0) s[k++] = v[i];
    if (!k) return -1;
    qsort(s, k, sizeof *s, cal_dcmp); return k & 1 ? s[k / 2] : (s[k / 2 - 1] + s[k / 2]) / 2;
}
// tiers as quality_tier.h: 0 top, 1 mid, 2 low
static struct cal_res cal_decide(const struct calib *c, int cur) {
    const double B = 1000.0 / 30;
    struct cal_res r = { cur, 30, 0, 0, cal_median(c->cpu, c->n), cal_median(c->gpu, c->n), cal_median(c->frame, c->n) };
    r.gpu_known = r.gpu > 0;
    double g = r.gpu_known ? r.gpu : r.frame;
    if (g > 1.40 * B) r.tier = cur + 2;
    else if (g > 0.85 * B) r.tier = cur + 1;
    else if (r.gpu_known && g < 0.50 * B && r.cpu < 0.70 * B) r.tier = cur - 1;
    if (r.tier > 2) r.tier = 2;
    if (r.tier < 0) r.tier = 0;
    r.cpu_bound = r.cpu > 0.85 * B;
    double worst = r.cpu > g ? r.cpu : g;
    if (r.gpu_known) r.fps = worst < 0.8 * 1000.0 / 60 ? 60 : worst < 0.8 * 1000.0 / 40 ? 40 : 30;
    return r;
}
// calibration.txt: "<key>\n<tier>\n<cpu> <gpu> <frame> <fps>\n". The tier for this key, or -1 (no file, another GPU or driver, unreadable)
static int cal_load(const char *path, const char *key) {
    FILE *f = fopen(path, "r"); if (!f) return -1;
    char k[512] = "", t[16] = ""; int tier = -1;
    if (fgets(k, sizeof k, f) && fgets(t, sizeof t, f)) { k[strcspn(k, "\r\n")] = 0; if (!strcmp(k, key)) { tier = atoi(t); if (t[0] < '0' || t[0] > '2') tier = -1; } }
    fclose(f); return tier;
}
static int cal_save(const char *path, const char *key, const struct cal_res *r) {
    char tmp[1200]; snprintf(tmp, sizeof tmp, "%s.tmp", path);
    FILE *f = fopen(tmp, "w"); if (!f) return 0;
    fprintf(f, "%s\n%d\n%.2f %.2f %.2f %d\n", key, r->tier, r->cpu, r->gpu, r->frame, r->fps);
    if (fclose(f)) return 0;
    return rename(tmp, path) == 0;
}
#endif
