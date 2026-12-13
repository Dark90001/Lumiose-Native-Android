// Performance calibration unit test (calib.h): which windows count, the GPU time taken back to the full scale, the tier step up or down by the medians, the
// frame rate note, no GPU times, and the saved file read back only for its own GPU and driver. Expected values are hand-written.
// Linux / WSL / macOS: cc -o /tmp/t_calib t_calib.c && /tmp/t_calib
#include "../calib.h"
#include <unistd.h>

static int fails, checks;
#define CHECK(c, m) do { checks++; if (!(c)) { printf("FAIL %s\n", m); fails++; } } while (0)
static struct calib run(double cpu, double gpu, double scale) {
    struct calib c = { .warm = 1 }; int done = 0, adds = 0;
    while (!done && adds < 40) { done = cal_add(&c, cpu, gpu, 33.3, scale, 0, 0); adds++; }
    return c;
}
int main(void) {
    { struct calib c = { .warm = 1 };
      CHECK(!cal_add(&c, 10, 10, 33, 1, 0, 0) && c.n == 0 && c.skipped == 1, "the first window after the request is left out");
      CHECK(!cal_add(&c, 10, 10, 33, 1, 1, 0) && c.n == 0, "a window with a loading screen is left out");
      CHECK(!cal_add(&c, 10, 10, 33, 1, 0, 3) && c.n == 0, "a window while the phone is hot (severe) is left out");
      CHECK(!cal_add(&c, 10, 10, 33, 1, 0, 2) && c.n == 1, "moderate heat still counts");
      CHECK(!cal_add(&c, 10, 12, 33, 0.5, 0, 0) && c.gpu[1] == 48, "GPU 12 ms at half scale counts as 48 ms at full scale");
      for (int i = 0; i < CAL_NEED - 3; i++) cal_add(&c, 10, 10, 33, 1, 0, 0);
      CHECK(cal_add(&c, 10, 10, 33, 1, 0, 0) && c.n == CAL_NEED, "done after CAL_NEED windows"); }
    { struct calib c = run(12, 30, 1); struct cal_res r = cal_decide(&c, 0);
      CHECK(r.tier == 1 && r.fps == 30, "top, GPU 30 of 33.3 ms (90 %): mid, 30 fps"); }
    { struct calib c = run(12, 50, 1); struct cal_res r = cal_decide(&c, 0);
      CHECK(r.tier == 2, "top, GPU 50 ms (150 %): two steps, low"); }
    { struct calib c = run(12, 50, 1); struct cal_res r = cal_decide(&c, 2);
      CHECK(r.tier == 2, "low stays low however slow"); }
    { struct calib c = run(10, 15, 1); struct cal_res r = cal_decide(&c, 1);
      CHECK(r.tier == 0 && r.fps == 40, "mid, CPU 10 / GPU 15 ms: top, 40 fps would hold"); }
    { struct calib c = run(8, 9, 1); struct cal_res r = cal_decide(&c, 0);
      CHECK(r.tier == 0 && r.fps == 60, "top, CPU 8 / GPU 9 ms: stays top, 60 fps would hold"); }
    { struct calib c = run(25, 12, 1); struct cal_res r = cal_decide(&c, 1);
      CHECK(r.tier == 1 && !r.cpu_bound, "mid, GPU light but CPU 25 ms (75 %): no heavier tier"); }
    { struct calib c = run(30, 12, 1); struct cal_res r = cal_decide(&c, 1);
      CHECK(r.cpu_bound && r.fps == 30, "CPU 30 ms: CPU-bound, 30 fps"); }
    { struct calib c = run(12, 20, 0.6); struct cal_res r = cal_decide(&c, 0);
      CHECK(r.tier == 2, "GPU 20 ms at 60 % scale = 55.6 ms at full: top to low"); }
    { struct calib c = run(10, -1, 1); struct cal_res r = cal_decide(&c, 1);
      CHECK(!r.gpu_known && r.tier == 2 && r.fps == 30, "no GPU times, frames at 33.3 ms (100 %): lighter only, low"); }
    { struct calib c = { 0 }; for (int i = 0; i < CAL_NEED; i++) cal_add(&c, 10, -1, 20, 1, 0, 0); struct cal_res r = cal_decide(&c, 1);
      CHECK(r.tier == 1, "no GPU times, frames at 20 ms: the tier stays (no heavier without GPU times)"); }
    { struct calib c = { 0 }; double g[] = { 10, 10, 10, 10, 90, 10, 10, 10, 10 }; for (int i = 0; i < CAL_NEED; i++) cal_add(&c, 10, g[i], 33, 1, 0, 0);
      CHECK(cal_decide(&c, 1).tier == 0, "one window's spike does not move the median"); }
    {   char p[] = "/tmp/t_calib_XXXXXX"; int fd = mkstemp(p); close(fd);
        struct cal_res r = { 1, 40, 1, 0, 11.5, 20.25, 33.3 };
        CHECK(cal_save(p, "Mali-G715|stock", &r), "saved");
        CHECK(cal_load(p, "Mali-G715|stock") == 1, "read back for the same GPU and driver");
        CHECK(cal_load(p, "Mali-G715|turnip") == -1, "another driver: not used");
        CHECK(cal_load("/nonexistent/calibration.txt", "x") == -1, "no file: -1");
        FILE *f = fopen(p, "w"); fprintf(f, "k\nx\n"); fclose(f);
        CHECK(cal_load(p, "k") == -1, "an unreadable tier: -1");
        unlink(p); }
    printf("%d of %d checks passed\n", checks - fails, checks);
    return fails != 0;
}
