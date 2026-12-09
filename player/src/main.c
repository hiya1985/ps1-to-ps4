/* ps1-to-ps4 player: a minimal libretro frontend for the PS4 that boots one PS1 game
 * packed inside the PKG (/app0/game/) with the statically linked PCSX ReARMed core.
 *
 * /app0/game/launch.txt   file=<cue|m3u|chd|pbp in /app0/game>
 *                         id=<TITLE_ID>            (save folder name)
 *                         <core option key>=<value> (optional, e.g. pcsx_rearmed_region=NTSC-J)
 * /app0/bios/             optional scph*.bin (otherwise the core's built-in HLE BIOS is used)
 * /data/ps1-to-ps4/<id>/  memory card, save states, log.txt
 *
 * Hotkeys (hold TOUCHPAD): +R1 save state, +L1 load state, +TRIANGLE next disc,
 * +R2 / +L2 game speed up / down (0.5x .. 3x), +SQUARE cheat menu,
 * +CIRCLE graphics: HD SMOOTH (xBR) / ORIGINAL.
 * Tap TOUCHPAD alone = SELECT.
 */
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <libretro.h>
#include "ps4.h"
#include "font.h"
#include "xbr.h"

/* ------------------------------------------------------------------ paths/log */
#define GAME_DIR "/app0/game"
#define BIOS_DIR "/app0/bios"
static char save_dir[256] = "/data/ps1-to-ps4/default";
static char game_file[512];
static FILE *logf;

static void plog(const char *fmt, ...)
{
    if (!logf) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(logf, fmt, ap);
    va_end(ap);
    fputc('\n', logf);
    fflush(logf);
}

static void core_log(enum retro_log_level level, const char *fmt, ...)
{
    if (!logf || level < RETRO_LOG_INFO) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(logf, fmt, ap);
    va_end(ap);
    fflush(logf);
}

static void mkdirs(const char *path)
{
    char tmp[256];
    snprintf(tmp, sizeof tmp, "%s", path);
    for (char *p = tmp + 1; *p; p++)
        if (*p == '/') { *p = 0; mkdir(tmp, 0777); *p = '/'; }
    mkdir(tmp, 0777);
}

/* ------------------------------------------------------------------ options */
#define MAX_OPTS 160
static struct { char key[64]; char val[64]; } opts[MAX_OPTS];
static int nopts;

static void opt_set(const char *k, const char *v, bool overwrite)
{
    for (int i = 0; i < nopts; i++)
        if (!strcmp(opts[i].key, k)) {
            if (overwrite) snprintf(opts[i].val, sizeof opts[i].val, "%s", v);
            return;
        }
    if (nopts < MAX_OPTS) {
        snprintf(opts[nopts].key, sizeof opts[0].key, "%s", k);
        snprintf(opts[nopts].val, sizeof opts[0].val, "%s", v);
        nopts++;
    }
}

static const char *opt_get(const char *k)
{
    for (int i = 0; i < nopts; i++)
        if (!strcmp(opts[i].key, k)) return opts[i].val;
    return NULL;
}

static bool opts_dirty;

/* Graphics modes (touchpad + CIRCLE switches, remembered per game in graphics.txt):
 *  HD SMOOTH - the xBR pixel-art upscaler (xbr.h) redraws every frame at 2x: blocky
 *              pixels, sprites, text and textures get smooth, clean edges. Dithering (the
 *              PS1's dot pattern) is off, because upscaled it looks like noise.
 *  ORIGINAL  - exactly what the PS1 drew. */
enum { GFX_ORIGINAL, GFX_SMOOTH, GFX_N };
static const char *gfx_name[GFX_N] = { "ORIGINAL", "HD SMOOTH" };
static const char *gfx_file[GFX_N] = { "original", "smooth" };
static int gfx_mode;
static volatile bool xbr_on;  /* xBR filter in video_cb */
static void gfx_apply(int m)
{
    gfx_mode = m;
    xbr_on = m == GFX_SMOOTH;
    opt_set("pcsx_rearmed_dithering", m == GFX_ORIGINAL ? "enabled" : "disabled", true);
    opts_dirty = true;
}

static char *trim(char *s)
{
    while (*s == ' ' || *s == '\t') s++;
    char *e = s + strlen(s);
    while (e > s && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r' || e[-1] == '\n')) *--e = 0;
    return s;
}

static void read_launch(void)
{
    FILE *f = fopen(GAME_DIR "/launch.txt", "r");
    if (!f) return;
    char line[512];
    while (fgets(line, sizeof line, f)) {
        char *eq = strchr(line, '=');
        if (!eq || line[0] == '#') continue;
        *eq = 0;
        char *k = trim(line), *v = trim(eq + 1);
        if (!strcmp(k, "file")) snprintf(game_file, sizeof game_file, GAME_DIR "/%s", v);
        else if (!strcmp(k, "id")) snprintf(save_dir, sizeof save_dir, "/data/ps1-to-ps4/%s", v);
        else opt_set(k, v, true);   /* core option override */
    }
    fclose(f);
}

/* legacy RETRO_ENVIRONMENT_SET_VARIABLES: "Description; default|other|..." */
static void take_defaults(const struct retro_variable *vars)
{
    for (; vars && vars->key; vars++) {
        const char *semi = strchr(vars->value, ';');
        if (!semi) continue;
        semi++;
        while (*semi == ' ') semi++;
        char def[64];
        size_t n = strcspn(semi, "|");
        if (n >= sizeof def) n = sizeof def - 1;
        memcpy(def, semi, n);
        def[n] = 0;
        opt_set(vars->key, def, false);   /* launch.txt values win */
    }
}

/* ------------------------------------------------------------------ video */
#define SCREEN_W 1920
#define SCREEN_H 1080
#define FB_SIZE  0x800000
static int video = -1;
static uint32_t *fb[2];
static int back_idx, shown_idx = -1;
static SceKernelEqueue flipq;
static enum retro_pixel_format pixfmt = RETRO_PIXEL_FORMAT_0RGB1555;
static bool frame_ready;
static int last_w, last_h;
static uint16_t xmap[SCREEN_W];
static uint16_t ymap[SCREEN_H];
static int out_x, out_w;
static uint32_t lut565[65536];
static uint32_t lut1555[32768];
static int osd_frames;
static uint32_t osd_color;
static char osd_text[48];

/* On-screen message: dark box at the top-left of the picture, a colored bar on its left
 * (green = saved, blue = loaded, yellow = disc, red = failed) and the text in white.
 * Drawn into each new frame while osd_frames > 0 (about 2 seconds). */
static void fill_rect(uint32_t *dst, int x, int y, int w, int h, uint32_t color)
{
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > SCREEN_W) w = SCREEN_W - x;
    if (y + h > SCREEN_H) h = SCREEN_H - y;
    for (int j = 0; j < h; j++) {
        uint32_t *row = dst + (y + j) * SCREEN_W + x;
        for (int i = 0; i < w; i++) row[i] = color;
    }
}

/* Text in the 5x7 font, each pixel drawn as scale x scale; at most max_chars characters
 * (the last one becomes '.' when cut). Returns the width drawn. */
static int draw_text(uint32_t *dst, int x, int y, int scale, uint32_t color, const char *s, int max_chars)
{
    int cw = 6 * scale, n = 0;
    int len = (int)strlen(s);
    for (int i = 0; i < len && n < max_chars; i++, n++) {
        char ch = (n == max_chars - 1 && i < len - 1) ? '.' : s[i];
        const uint8_t *g = font_glyph(ch);
        for (int r = 0; r < 7; r++)
            for (int c = 0; c < 5; c++)
                if (g[r] & (0x10 >> c))
                    fill_rect(dst, x + n * cw + c * scale, y + r * scale, scale, scale, color);
    }
    return n * cw;
}

#define OSD_SCALE 5
static void osd_draw(uint32_t *dst)
{
    int len = (int)strlen(osd_text);
    int bx = out_x + 32, by = 32;
    int bw = 24 + 12 + len * 6 * OSD_SCALE + 12, bh = 7 * OSD_SCALE + 32;
    fill_rect(dst, bx, by, bw, bh, 0xFF14161Cu);
    fill_rect(dst, bx, by, 12, bh, osd_color);
    draw_text(dst, bx + 36, by + 16, OSD_SCALE, 0xFFFFFFFFu, osd_text, 40);
}

static int video_init(void)
{
    video = sceVideoOutOpen(255, 0, 0, NULL);
    if (video < 0) return video;
    int64_t phys = 0;
    int r = sceKernelAllocateDirectMemory(0, sceKernelGetDirectMemorySize(), FB_SIZE * 2,
                                          0x200000, 3 /* WC garlic */, &phys);
    if (r) return r;
    void *mem = NULL;
    r = sceKernelMapDirectMemory(&mem, FB_SIZE * 2, 0x33, 0, phys, 0x200000);
    if (r) return r;
    memset(mem, 0, FB_SIZE * 2);
    fb[0] = mem;
    fb[1] = (uint32_t *)((char *)mem + FB_SIZE);
    uint8_t attr[64];
    memset(attr, 0, sizeof attr);
    sceVideoOutSetBufferAttribute(attr, 0x80000000u, 1, 0, SCREEN_W, SCREEN_H, SCREEN_W);
    r = sceVideoOutRegisterBuffers(video, 0, (void *const *)fb, 2, attr);
    if (r) return r;
    sceVideoOutSetFlipRate(video, 0);
    sceKernelCreateEqueue(&flipq, "ps1flip");
    sceVideoOutAddFlipEvent(flipq, video, NULL);

    for (uint32_t i = 0; i < 65536; i++) {
        uint32_t r5 = (i >> 11) & 31, g6 = (i >> 5) & 63, b5 = i & 31;
        lut565[i] = 0xFF000000u | ((r5 << 3 | r5 >> 2) << 16) | ((g6 << 2 | g6 >> 4) << 8) | (b5 << 3 | b5 >> 2);
    }
    for (uint32_t i = 0; i < 32768; i++) {
        uint32_t r5 = (i >> 10) & 31, g5 = (i >> 5) & 31, b5 = i & 31;
        lut1555[i] = 0xFF000000u | ((r5 << 3 | r5 >> 2) << 16) | ((g5 << 3 | g5 >> 2) << 8) | (b5 << 3 | b5 >> 2);
    }
    return 0;
}

static void setup_scale(int w, int h)
{
    /* 4:3 picture, full height; the PS1's many widths (256..640) all stretch to 1440 */
    out_w = SCREEN_H * 4 / 3;
    out_x = (SCREEN_W - out_w) / 2;
    for (int x = 0; x < out_w; x++) xmap[x] = (uint16_t)((uint64_t)x * w / out_w);
    for (int y = 0; y < SCREEN_H; y++) ymap[y] = (uint16_t)((uint64_t)y * h / SCREEN_H);
    last_w = w;
    last_h = h;
    /* clear both buffers so old borders don't linger after a resolution change */
    memset(fb[0], 0, FB_SIZE);
    memset(fb[1], 0, FB_SIZE);
}

static uint64_t st_vid_us, st_vid_max;
static unsigned st_vid_n;

/* game speed (touchpad + R2 faster, + L2 slower). At more than 1x several emulated frames
 * run per TV refresh and only the last one is drawn. */
static const double speeds[] = { 0.5, 0.75, 1.0, 1.5, 2.0, 3.0 };
#define SPEED_NORMAL 2
#define N_SPEEDS (int)(sizeof speeds / sizeof speeds[0])
static int speed_idx = SPEED_NORMAL;
static volatile double game_speed = 1.0;
static bool skip_draw;

/* HD SMOOTH: the frame is turned into XRGB, upscaled 2x with xBR, then scaled to the screen.
 * Only for normal PS1 resolutions; 640x480 hi-res frames would cost too much, so they are
 * shown as they are. */
#define XBR_MAX_PIXELS (400 * 256)
static uint32_t xbr_src[XBR_MAX_PIXELS];
static int xbr_yuvbuf[XBR_MAX_PIXELS];
static uint32_t xbr_out[XBR_MAX_PIXELS * 4];
static int *yuv565, *yuv1555;      /* colour -> packed YUV for xBR, built on first use */

/* Scale screen rows y0..y1-1 from a frame (nearest neighbour). The framebuffer is
 * write-combined memory: writing is fast, READING it back is very slow, so each scaled
 * line is built in a cached buffer and only written out. */
static void scale_rows(const void *data, size_t pitch, int fmt, uint32_t *dst, uint32_t *line,
                       int y0, int y1)
{
    int prev = -1;
    for (int y = y0; y < y1; y++) {
        int sy = ymap[y];
        if (sy != prev) {
            prev = sy;
            const uint8_t *src = (const uint8_t *)data + (size_t)sy * pitch;
            if (fmt == RETRO_PIXEL_FORMAT_XRGB8888) {
                const uint32_t *s = (const uint32_t *)src;
                for (int x = 0; x < out_w; x++) line[x] = s[xmap[x]] | 0xFF000000u;
            } else if (fmt == RETRO_PIXEL_FORMAT_RGB565) {
                const uint16_t *s = (const uint16_t *)src;
                for (int x = 0; x < out_w; x++) line[x] = lut565[s[xmap[x]]];
            } else {
                const uint16_t *s = (const uint16_t *)src;
                for (int x = 0; x < out_w; x++) line[x] = lut1555[s[xmap[x]] & 0x7FFF];
            }
        }
        memcpy(dst + y * SCREEN_W + out_x, line, out_w * 4);
    }
}

/* Worker pool: each frame's xBR and screen scaling are split into horizontal bands, one
 * per CPU core (the main thread takes band 0). xBR alone took ~15 ms on one PS4 core. */
#define MAX_BANDS 4
static int pool_n = 1;                 /* bands in use = 1 + workers that started */
static bool pool_started;
static pthread_mutex_t pool_m = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t pool_go = PTHREAD_COND_INITIALIZER, pool_done = PTHREAD_COND_INITIALIZER;
static unsigned pool_gen;
static int pool_left;
static struct { int phase; const void *data; size_t pitch; int fmt; unsigned w, h; uint32_t *dst; } job;
static uint32_t band_line[MAX_BANDS][SCREEN_W] __attribute__((aligned(64)));

static void band_work(int b)
{
    int n = pool_n;
    if (job.phase == 0) {
        int y0 = (int)job.h * b / n, y1 = (int)job.h * (b + 1) / n;
        xbr2x(xbr_src, xbr_yuvbuf, job.w, job.h, job.w, xbr_out, 2 * job.w, y0, y1);
    } else {
        scale_rows(job.data, job.pitch, job.fmt, job.dst, band_line[b], SCREEN_H * b / n,
                   SCREEN_H * (b + 1) / n);
    }
}

static void *pool_worker(void *arg)
{
    int b = (int)(intptr_t)arg;
    unsigned gen = 0;
    for (;;) {
        pthread_mutex_lock(&pool_m);
        while (pool_gen == gen) pthread_cond_wait(&pool_go, &pool_m);
        gen = pool_gen;
        pthread_mutex_unlock(&pool_m);
        band_work(b);
        pthread_mutex_lock(&pool_m);
        if (--pool_left == 0) pthread_cond_signal(&pool_done);
        pthread_mutex_unlock(&pool_m);
    }
    return NULL;
}

static void pool_run(int phase)
{
    if (!pool_started) {
        pool_started = true;
        for (int b = 1; b < MAX_BANDS; b++) {
            pthread_t t;
            if (pthread_create(&t, NULL, pool_worker, (void *)(intptr_t)b) != 0) break;
            pool_n = b + 1;
        }
        plog("video: %d threads", pool_n);
    }
    job.phase = phase;
    if (pool_n > 1) {
        pthread_mutex_lock(&pool_m);
        pool_left = pool_n - 1;
        pool_gen++;
        pthread_cond_broadcast(&pool_go);
        pthread_mutex_unlock(&pool_m);
    }
    band_work(0);
    if (pool_n > 1) {
        pthread_mutex_lock(&pool_m);
        while (pool_left) pthread_cond_wait(&pool_done, &pool_m);
        pthread_mutex_unlock(&pool_m);
    }
}

static void video_cb(const void *data, unsigned w, unsigned h, size_t pitch)
{
    if (!data || !w || !h) return;   /* dupe frame: keep showing the last one */
    if (skip_draw) return;           /* fast forward: a later frame this refresh is shown */
    uint64_t t0 = sceKernelGetProcessTime();
    int fmt = pixfmt;
    if (xbr_on && w * h <= XBR_MAX_PIXELS) {
        if (!yuv565) {
            yuv565 = malloc(65536 * sizeof(int));
            yuv1555 = malloc(32768 * sizeof(int));
            for (int i = 0; i < 65536; i++) yuv565[i] = xbr_yuv(lut565[i]);
            for (int i = 0; i < 32768; i++) yuv1555[i] = xbr_yuv(lut1555[i]);
        }
        for (unsigned y = 0; y < h; y++) {
            const uint8_t *src = (const uint8_t *)data + (size_t)y * pitch;
            uint32_t *d = xbr_src + y * w;
            int *yv = xbr_yuvbuf + y * w;
            if (pixfmt == RETRO_PIXEL_FORMAT_XRGB8888) {
                const uint32_t *s = (const uint32_t *)src;
                for (unsigned x = 0; x < w; x++) { d[x] = s[x] | 0xFF000000u; yv[x] = xbr_yuv(d[x]); }
            } else if (pixfmt == RETRO_PIXEL_FORMAT_RGB565) {
                const uint16_t *s = (const uint16_t *)src;
                for (unsigned x = 0; x < w; x++) { d[x] = lut565[s[x]]; yv[x] = yuv565[s[x]]; }
            } else {
                const uint16_t *s = (const uint16_t *)src;
                for (unsigned x = 0; x < w; x++) { d[x] = lut1555[s[x] & 0x7FFF]; yv[x] = yuv1555[s[x] & 0x7FFF]; }
            }
        }
        job.w = w;
        job.h = h;
        pool_run(0);
        data = xbr_out;
        w *= 2;
        h *= 2;
        pitch = w * 4;
        fmt = RETRO_PIXEL_FORMAT_XRGB8888;
    }
    if ((int)w != last_w || (int)h != last_h) setup_scale(w, h);
    uint32_t *dst = fb[back_idx];
    job.data = data;
    job.pitch = pitch;
    job.fmt = fmt;
    job.dst = dst;
    pool_run(1);
    uint64_t dt = sceKernelGetProcessTime() - t0;
    st_vid_us += dt;
    st_vid_n++;
    if (dt > st_vid_max) st_vid_max = dt;
    if (osd_frames > 0) osd_draw(dst);
    frame_ready = true;
}

static void video_flip(void)
{
    int idx = frame_ready ? back_idx : shown_idx;
    if (idx < 0) idx = back_idx;
    sceVideoOutSubmitFlip(video, idx, 1 /* vsync */, 0);
    uint8_t ev[64];
    int n = 0;
    sceKernelWaitEqueue(flipq, ev, 1, &n, NULL);
    if (frame_ready) {
        shown_idx = back_idx;
        back_idx ^= 1;
        frame_ready = false;
    }
    if (osd_frames > 0) osd_frames--;
}

#define OSD_GREEN  0xFF20D040u
#define OSD_BLUE   0xFF2080FFu
#define OSD_YELLOW 0xFFFFC000u
#define OSD_RED    0xFFE02020u

static void osd(uint32_t color, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(osd_text, sizeof osd_text, fmt, ap);
    va_end(ap);
    osd_color = color;
    osd_frames = 120;   /* ~2 s */
}

/* ------------------------------------------------------------------ audio */
#define OUT_RATE 48000
#define GRAIN    512
#define RING     16384           /* stereo frames (~340 ms) */
static int16_t ring[RING * 2];
static volatile unsigned rd, wr;  /* frame counters; fill = wr - rd */
static pthread_mutex_t amtx = PTHREAD_MUTEX_INITIALIZER;
static double in_rate = 44100.0, rs_pos;
static int16_t rs_prev[2];
static int aport = -1;

/* perf / audio stats, logged every few seconds (see perf_tick) */
static volatile unsigned st_underruns, st_dropped;
static unsigned st_in_frames, st_peak, st_runs;
static uint64_t st_run_us, st_run_max;

static void *audio_thread(void *arg)
{
    (void)arg;
    static int16_t out[GRAIN * 2] __attribute__((aligned(64)));
    for (;;) {
        pthread_mutex_lock(&amtx);
        unsigned fill = wr - rd;
        if (fill >= GRAIN) {
            for (int i = 0; i < GRAIN; i++) {
                unsigned p = (rd + i) % RING;
                out[i * 2] = ring[p * 2];
                out[i * 2 + 1] = ring[p * 2 + 1];
            }
            rd += GRAIN;
        } else {
            memset(out, 0, sizeof out);   /* underrun: silence keeps the port's timing */
            st_underruns++;
        }
        pthread_mutex_unlock(&amtx);
        sceAudioOutOutput(aport, out);
    }
    return NULL;
}

static void audio_init(void)
{
    sceAudioOutInit();
    aport = sceAudioOutOpen(AUDIO_OUT_USER_SYSTEM, AUDIO_OUT_PORT_MAIN, 0, GRAIN, OUT_RATE, AUDIO_OUT_S16_STEREO);
    plog("audio port 0x%08X", aport);
    if (aport < 0) return;
    pthread_t t;
    pthread_create(&t, NULL, audio_thread, NULL);
}

/* linear resampler from the core rate to 48 kHz, with a small rate nudge that keeps the
 * ring about half full (absorbs the 59.94 vs 60 Hz difference without pops) */
static size_t audio_batch_cb(const int16_t *data, size_t frames)
{
    if (aport < 0) return frames;
    pthread_mutex_lock(&amtx);
    unsigned fill = wr - rd;
    double target = RING / 4.0;
    double adjust = 1.0 + 0.005 * ((target - (double)fill) / target);
    /* at other speeds the core makes audio faster/slower than real time: play it back
     * sped up / slowed down (higher / lower pitch) so the ring neither overflows nor drains */
    double step = in_rate * game_speed / OUT_RATE / adjust;
    st_in_frames += frames;
    for (size_t i = 0; i < frames; i++) {
        const int16_t *cur = data + i * 2;
        unsigned a = (unsigned)abs(cur[0]), b = (unsigned)abs(cur[1]);
        if (a > st_peak) st_peak = a;
        if (b > st_peak) st_peak = b;
        while (rs_pos < 1.0) {
            if (wr - rd >= RING - 1) { st_dropped++; break; }   /* overflow: drop */
            unsigned p = wr % RING;
            ring[p * 2]     = (int16_t)(rs_prev[0] + (cur[0] - rs_prev[0]) * rs_pos);
            ring[p * 2 + 1] = (int16_t)(rs_prev[1] + (cur[1] - rs_prev[1]) * rs_pos);
            wr++;
            rs_pos += step;
        }
        rs_pos -= 1.0;
        if (rs_pos < 0) rs_pos = 0;
        rs_prev[0] = cur[0];
        rs_prev[1] = cur[1];
    }
    pthread_mutex_unlock(&amtx);
    return frames;
}

static void audio_sample_cb(int16_t l, int16_t r)
{
    int16_t s[2] = { l, r };
    audio_batch_cb(s, 1);
}

/* ------------------------------------------------------------------ input */
static int pad = -1;
static uint32_t buttons, prev_buttons;
static uint8_t sticks[4] = { 128, 128, 128, 128 };
static int select_pulse;
static bool touch_combo;

static void pad_init(void)
{
    struct { int priority; } params = { 700 };
    sceUserServiceInitialize(&params);
    int uid = -1;
    sceUserServiceGetInitialUser(&uid);
    scePadInit();
    pad = scePadOpen(uid, 0, 0, NULL);
    plog("pad handle %d", pad);
}

static void input_poll_cb(void)
{
    uint8_t data[256];
    memset(data, 0, sizeof data);
    prev_buttons = buttons;
    if (pad >= 0 && scePadReadState(pad, data) == 0) {
        memcpy(&buttons, data, 4);
        if (data[4] | data[5] | data[6] | data[7]) memcpy(sticks, data + 4, 4);
    } else {
        buttons = 0;
    }
}

static bool held(uint32_t b) { return (buttons & b) != 0; }
static bool pressed(uint32_t b) { return (buttons & b) && !(prev_buttons & b); }

static int16_t input_state_cb(unsigned port, unsigned device, unsigned index, unsigned id)
{
    if (port != 0) return 0;
    bool touch = held(BTN_TOUCHPAD);
    unsigned dev = device & RETRO_DEVICE_MASK;
    if (dev == RETRO_DEVICE_JOYPAD) {
        static const uint32_t map[16] = {
            [RETRO_DEVICE_ID_JOYPAD_B] = BTN_CROSS,     [RETRO_DEVICE_ID_JOYPAD_Y] = BTN_SQUARE,
            [RETRO_DEVICE_ID_JOYPAD_START] = BTN_OPTIONS,
            [RETRO_DEVICE_ID_JOYPAD_UP] = BTN_UP,       [RETRO_DEVICE_ID_JOYPAD_DOWN] = BTN_DOWN,
            [RETRO_DEVICE_ID_JOYPAD_LEFT] = BTN_LEFT,   [RETRO_DEVICE_ID_JOYPAD_RIGHT] = BTN_RIGHT,
            [RETRO_DEVICE_ID_JOYPAD_A] = BTN_CIRCLE,    [RETRO_DEVICE_ID_JOYPAD_X] = BTN_TRIANGLE,
            [RETRO_DEVICE_ID_JOYPAD_L] = BTN_L1,        [RETRO_DEVICE_ID_JOYPAD_R] = BTN_R1,
            [RETRO_DEVICE_ID_JOYPAD_L2] = BTN_L2,       [RETRO_DEVICE_ID_JOYPAD_R2] = BTN_R2,
            [RETRO_DEVICE_ID_JOYPAD_L3] = BTN_L3,       [RETRO_DEVICE_ID_JOYPAD_R3] = BTN_R3,
        };
        if (id == RETRO_DEVICE_ID_JOYPAD_MASK) {
            int16_t m = 0;
            for (unsigned i = 0; i < 16; i++)
                if (input_state_cb(port, RETRO_DEVICE_JOYPAD, 0, i)) m |= (int16_t)(1 << i);
            return m;
        }
        if (id == RETRO_DEVICE_ID_JOYPAD_SELECT) return select_pulse > 0;
        if (id >= 16 || touch) return 0;   /* while TOUCHPAD is held, buttons are hotkeys */
        return held(map[id]) ? 1 : 0;
    }
    if (dev == RETRO_DEVICE_ANALOG && index <= RETRO_DEVICE_INDEX_ANALOG_RIGHT && id <= 1) {
        int v = sticks[index * 2 + id] - 128;
        v *= 256;
        if (v > 32767) v = 32767;
        if (v < -32768) v = -32768;
        return (int16_t)v;
    }
    return 0;
}

/* ------------------------------------------------------------------ disk control */
static struct retro_disk_control_callback disk;
static bool have_disk;

static void next_disc(void)
{
    if (!have_disk || !disk.get_num_images) { osd(OSD_RED, "DISC CHANGE NOT AVAILABLE"); return; }
    unsigned n = disk.get_num_images();
    if (n < 2) { osd(OSD_RED, "ONLY 1 DISC"); return; }
    unsigned i = (disk.get_image_index() + 1) % n;
    disk.set_eject_state(true);
    disk.set_image_index(i);
    disk.set_eject_state(false);
    plog("disc -> %u/%u", i + 1, n);
    osd(OSD_YELLOW, "DISC %u / %u", i + 1, n);
}

/* ------------------------------------------------------------------ environment */
static bool environ_cb(unsigned cmd, void *data)
{
    switch (cmd) {
    case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
        ((struct retro_log_callback *)data)->log = core_log;
        return true;
    case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: {
        enum retro_pixel_format f = *(const enum retro_pixel_format *)data;
        if (f > RETRO_PIXEL_FORMAT_RGB565) return false;
        pixfmt = f;
        plog("pixel format %d", (int)f);
        return true;
    }
    case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
        *(const char **)data = BIOS_DIR;
        return true;
    case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
        *(const char **)data = save_dir;
        return true;
    case RETRO_ENVIRONMENT_GET_CAN_DUPE:
        *(bool *)data = true;
        return true;
    case RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
        *(unsigned *)data = 0;   /* core falls back to SET_VARIABLES */
        return true;
    case RETRO_ENVIRONMENT_SET_VARIABLES:
        take_defaults((const struct retro_variable *)data);
        return true;
    case RETRO_ENVIRONMENT_GET_VARIABLE: {
        struct retro_variable *v = data;
        v->value = opt_get(v->key);
        return v->value != NULL;
    }
    case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
        *(bool *)data = opts_dirty;    /* set when an option changes in game (HD toggle) */
        opts_dirty = false;
        return true;
    case RETRO_ENVIRONMENT_SET_DISK_CONTROL_INTERFACE:
        memcpy(&disk, data, sizeof disk);
        have_disk = true;
        return true;
    case RETRO_ENVIRONMENT_GET_LANGUAGE:
        *(unsigned *)data = RETRO_LANGUAGE_ENGLISH;
        return true;
    default:
        return false;
    }
}

/* ------------------------------------------------------------------ saves */
static uint8_t *sram_copy;
static size_t sram_size;

static void path_in_save(char *out, size_t n, const char *name)
{
    snprintf(out, n, "%s/%s", save_dir, name);
}

static void sram_load(void)
{
    sram_size = retro_get_memory_size(RETRO_MEMORY_SAVE_RAM);
    uint8_t *mem = retro_get_memory_data(RETRO_MEMORY_SAVE_RAM);
    if (!sram_size || !mem) return;
    sram_copy = malloc(sram_size);
    char p[300];
    path_in_save(p, sizeof p, "card1.mcd");
    FILE *f = fopen(p, "rb");
    if (f) {
        size_t got = fread(mem, 1, sram_size, f);
        fclose(f);
        plog("memory card loaded (%zu bytes)", got);
    }
    memcpy(sram_copy, mem, sram_size);
}

static void sram_flush(void)
{
    uint8_t *mem = retro_get_memory_data(RETRO_MEMORY_SAVE_RAM);
    if (!sram_copy || !mem || !memcmp(mem, sram_copy, sram_size)) return;
    char p[300], tmp[310];
    path_in_save(p, sizeof p, "card1.mcd");
    snprintf(tmp, sizeof tmp, "%s.tmp", p);
    FILE *f = fopen(tmp, "wb");
    if (!f) { plog("memory card write failed: %d", errno); return; }
    fwrite(mem, 1, sram_size, f);
    fclose(f);
    rename(tmp, p);
    memcpy(sram_copy, mem, sram_size);
    plog("memory card saved");
}

static void state_save(void)
{
    size_t n = retro_serialize_size();
    void *buf = n ? malloc(n) : NULL;
    bool ok = buf && retro_serialize(buf, n);
    if (ok) {
        char p[300];
        path_in_save(p, sizeof p, "state0.bin");
        FILE *f = fopen(p, "wb");
        ok = f && fwrite(buf, 1, n, f) == n;
        if (f) fclose(f);
    }
    free(buf);
    plog("save state: %s", ok ? "ok" : "failed");
    if (ok) osd(OSD_GREEN, "STATE SAVED");
    else osd(OSD_RED, "SAVE FAILED");
}

static void state_load(void)
{
    char p[300];
    path_in_save(p, sizeof p, "state0.bin");
    FILE *f = fopen(p, "rb");
    bool ok = false;
    if (f) {
        fseek(f, 0, SEEK_END);
        long n = ftell(f);
        fseek(f, 0, SEEK_SET);
        void *buf = n > 0 ? malloc(n) : NULL;
        if (buf && fread(buf, 1, n, f) == (size_t)n) ok = retro_unserialize(buf, n);
        free(buf);
        fclose(f);
    }
    plog("load state: %s", ok ? "ok" : "failed");
    if (ok) osd(OSD_BLUE, "STATE LOADED");
    else osd(OSD_RED, f ? "LOAD FAILED" : "NO SAVE STATE YET");
}

/* ------------------------------------------------------------------ cheats */
/* Cheats are RetroArch .cht files, read from /data/ps1-to-ps4/<id>/cheats.cht (so they can be
 * added or changed over FTP without rebuilding the PKG), else from /app0/game/cheats.cht.
 * The ones switched on are remembered by name in /data/ps1-to-ps4/<id>/cheats_on.txt. */
#define MAX_CHEATS 512
typedef struct { char desc[80]; char *code; bool on; } Cheat;
static Cheat cheats[MAX_CHEATS];
static int ncheats;
static bool menu_open;
static int menu_sel, menu_top, menu_hold;
static uint32_t *menu_snap;          /* the game picture behind the menu */
static const char *cheat_src = "";

static char *unquote(char *v)
{
    v = trim(v);
    size_t n = strlen(v);
    if (n >= 2 && v[0] == '"' && v[n - 1] == '"') { v[n - 1] = 0; v++; }
    return v;
}

static void cheats_apply(void)
{
    retro_cheat_reset();
    int k = 0;
    for (int i = 0; i < ncheats; i++)
        if (cheats[i].on) retro_cheat_set(k++, true, cheats[i].code);
    plog("cheats: %d on", k);
}

static void cheats_save(void)
{
    char p[300];
    path_in_save(p, sizeof p, "cheats_on.txt");
    FILE *f = fopen(p, "w");
    if (!f) return;
    for (int i = 0; i < ncheats; i++)
        if (cheats[i].on) fprintf(f, "%s\n", cheats[i].desc);
    fclose(f);
}

static void cheats_load(void)
{
    static Cheat raw[MAX_CHEATS];
    int nraw = 0;
    char p[300];
    path_in_save(p, sizeof p, "cheats.cht");
    FILE *f = fopen(p, "r");
    cheat_src = "/data";
    if (!f) { f = fopen(GAME_DIR "/cheats.cht", "r"); cheat_src = "PKG"; }
    if (!f) { plog("cheats: none for this game"); return; }
    char line[2048];
    while (fgets(line, sizeof line, f)) {
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = 0;
        int idx;
        char key[16];
        if (sscanf(trim(line), "cheat%d_%15s", &idx, key) != 2 || idx < 0 || idx >= MAX_CHEATS) continue;
        char *v = unquote(eq + 1);
        if (idx >= nraw) nraw = idx + 1;
        if (!strcmp(key, "desc")) snprintf(raw[idx].desc, sizeof raw[idx].desc, "%s", v);
        else if (!strcmp(key, "code")) { free(raw[idx].code); raw[idx].code = strdup(v); }
    }
    fclose(f);
    for (int i = 0; i < nraw; i++) {          /* keep entries that have a code */
        if (!raw[i].code || !raw[i].code[0]) continue;
        cheats[ncheats] = raw[i];
        if (!cheats[ncheats].desc[0]) snprintf(cheats[ncheats].desc, sizeof cheats[0].desc, "Cheat %d", i + 1);
        ncheats++;
    }
    path_in_save(p, sizeof p, "cheats_on.txt");
    if ((f = fopen(p, "r"))) {
        while (fgets(line, sizeof line, f)) {
            char *d = trim(line);
            for (int i = 0; i < ncheats; i++)
                if (!strcmp(cheats[i].desc, d)) cheats[i].on = true;
        }
        fclose(f);
    }
    plog("cheats: %d loaded from %s", ncheats, cheat_src);
    cheats_apply();
}

static int cheats_on_count(void)
{
    int n = 0;
    for (int i = 0; i < ncheats; i++) n += cheats[i].on;
    return n;
}

#define MENU_ROW_H  38
#define MENU_SCALE  3
static void menu_open_now(void)
{
    if (!menu_snap) menu_snap = malloc((size_t)SCREEN_W * SCREEN_H * 4);
    int src = shown_idx >= 0 ? shown_idx : back_idx;
    if (menu_snap) memcpy(menu_snap, fb[src], (size_t)SCREEN_W * SCREEN_H * 4);   /* one slow read */
    menu_open = true;
    menu_hold = 0;
    plog("cheat menu opened (%d cheats)", ncheats);
}

static void menu_draw(uint32_t *dst)
{
    if (menu_snap) memcpy(dst, menu_snap, (size_t)SCREEN_W * SCREEN_H * 4);
    int x0 = out_x + 40, w = out_w - 80, y0 = 50, h = SCREEN_H - 100;
    fill_rect(dst, x0, y0, w, h, 0xFF0E1116u);
    fill_rect(dst, x0, y0, w, 6, OSD_YELLOW);
    char hdr[64];
    snprintf(hdr, sizeof hdr, "CHEATS   %d ON", cheats_on_count());
    draw_text(dst, x0 + 32, y0 + 30, 5, 0xFFFFFFFFu, hdr, 30);
    int list_y = y0 + 100, list_h = h - 100 - 70;
    int rows = list_h / MENU_ROW_H;
    int max_chars = (w - 64 - 6 * 6 * MENU_SCALE) / (6 * MENU_SCALE);
    if (!ncheats) {
        draw_text(dst, x0 + 32, list_y + 10, 4, 0xFFFFFFFFu, "NO CHEATS FOR THIS GAME", 40);
        const char *id = strrchr(save_dir, '/');
        char hint[128];
        snprintf(hint, sizeof hint, "ADD /DATA/PS1-TO-PS4/%s/CHEATS.CHT OVER FTP", id ? id + 1 : "?");
        draw_text(dst, x0 + 32, list_y + 70, MENU_SCALE, 0xFF9AA3B5u, hint, max_chars + 6);
    }
    if (menu_sel < menu_top) menu_top = menu_sel;
    if (menu_sel >= menu_top + rows) menu_top = menu_sel - rows + 1;
    for (int r = 0; r < rows && menu_top + r < ncheats; r++) {
        int i = menu_top + r, y = list_y + r * MENU_ROW_H;
        if (i == menu_sel) fill_rect(dst, x0 + 16, y - 6, w - 32, MENU_ROW_H - 2, 0xFF27324Au);
        draw_text(dst, x0 + 32, y + 2, MENU_SCALE, cheats[i].on ? OSD_GREEN : 0xFF5C6475u,
                  cheats[i].on ? "ON " : "OFF", 3);
        draw_text(dst, x0 + 32 + 6 * 6 * MENU_SCALE, y + 2, MENU_SCALE,
                  cheats[i].on ? 0xFFFFFFFFu : 0xFFC8CDD8u, cheats[i].desc, max_chars);
    }
    if (ncheats > rows) {                       /* scroll bar */
        int bar_h = list_h * rows / ncheats, bar_y = list_y + list_h * menu_top / ncheats;
        fill_rect(dst, x0 + w - 14, bar_y, 6, bar_h, 0xFF5C6475u);
    }
    draw_text(dst, x0 + 32, y0 + h - 52, MENU_SCALE, 0xFF9AA3B5u,
              "X ON/OFF    O CLOSE    UP/DOWN MOVE    L1/R1 PAGE", max_chars + 6);
}

/* One frame of the menu: read the pad, handle it, draw into the back buffer. */
static void menu_frame(void)
{
    input_poll_cb();
    if (pressed(BTN_CIRCLE) || pressed(BTN_OPTIONS) || (held(BTN_TOUCHPAD) && pressed(BTN_SQUARE))) {
        menu_open = false;
        touch_combo = true;
        cheats_save();
        int n = cheats_on_count();
        if (n) osd(OSD_GREEN, "%d CHEAT%s ON", n, n == 1 ? "" : "S");
        else osd(OSD_YELLOW, "CHEATS OFF");
        plog("cheat menu closed, %d on", n);
        return;
    }
    int rows = (SCREEN_H - 100 - 100 - 70) / MENU_ROW_H;
    uint32_t dir = held(BTN_UP) ? BTN_UP : held(BTN_DOWN) ? BTN_DOWN : 0;
    menu_hold = dir ? menu_hold + 1 : 0;
    if (dir && (menu_hold == 1 || (menu_hold > 18 && menu_hold % 3 == 0)) && ncheats) {
        menu_sel += dir == BTN_UP ? -1 : 1;
        if (menu_sel < 0) menu_sel = ncheats - 1;
        if (menu_sel >= ncheats) menu_sel = 0;
    }
    if (pressed(BTN_L1) && ncheats) { menu_sel -= rows; if (menu_sel < 0) menu_sel = 0; }
    if (pressed(BTN_R1) && ncheats) { menu_sel += rows; if (menu_sel >= ncheats) menu_sel = ncheats - 1; }
    if (pressed(BTN_CROSS) && ncheats) {
        cheats[menu_sel].on = !cheats[menu_sel].on;
        cheats_apply();
    }
    menu_draw(fb[back_idx]);
    frame_ready = true;
}

static void hd_toggle(void)
{
    gfx_apply((gfx_mode + 1) % GFX_N);
    char p[300];
    path_in_save(p, sizeof p, "graphics.txt");     /* remembered per game */
    FILE *f = fopen(p, "w");
    if (f) { fprintf(f, "%s\n", gfx_file[gfx_mode]); fclose(f); }
    osd(gfx_mode == GFX_ORIGINAL ? OSD_YELLOW : OSD_GREEN, "GRAPHICS %s", gfx_name[gfx_mode]);
    plog("graphics %s", gfx_name[gfx_mode]);
}

static void set_speed(int i)
{
    speed_idx = i;
    game_speed = speeds[i];
    char s[16];
    snprintf(s, sizeof s, "%g", speeds[i]);
    osd(i == SPEED_NORMAL ? OSD_GREEN : OSD_YELLOW, "SPEED %sX%s", s, i == SPEED_NORMAL ? " NORMAL" : "");
    plog("speed %sx", s);
}

static void hotkeys(void)
{
    if (held(BTN_TOUCHPAD)) {
        if (pressed(BTN_SQUARE)) { menu_open_now(); touch_combo = true; }
        if (pressed(BTN_R1)) { state_save(); touch_combo = true; }
        if (pressed(BTN_L1)) { state_load(); touch_combo = true; }
        if (pressed(BTN_TRIANGLE)) { next_disc(); touch_combo = true; }
        if (pressed(BTN_CIRCLE)) { hd_toggle(); touch_combo = true; }
        if (pressed(BTN_R2) || pressed(BTN_L2)) {
            speed_idx += pressed(BTN_R2) ? 1 : -1;
            if (speed_idx < 0) speed_idx = 0;
            if (speed_idx >= N_SPEEDS) speed_idx = N_SPEEDS - 1;
            set_speed(speed_idx);
            touch_combo = true;
        }
        if (buttons & ~BTN_TOUCHPAD & 0xFFFF) touch_combo = true;
    } else if (prev_buttons & BTN_TOUCHPAD) {
        if (!touch_combo) select_pulse = 6;   /* tap = SELECT for a few frames */
        touch_combo = false;
    }
    if (select_pulse > 0) select_pulse--;
}

/* ------------------------------------------------------------------ watchdog */
/* The main loop bumps `beat` and records what it's doing in `phase`. If the beat stops,
 * a separate thread logs where the loop is stuck, so a freeze leaves a trace in log.txt. */
enum { PH_RUN = 1, PH_FLIP, PH_SRAM, PH_HOTKEYS };
static const char *phase_name[] = { "?", "emulation (retro_run)", "video flip", "memory card save", "hotkeys" };
static volatile int phase;
static volatile unsigned beat;

static void *watchdog(void *arg)
{
    (void)arg;
    unsigned last = 0;
    int stuck = 0;
    for (;;) {
        sceKernelUsleep(2000000);
        if (beat == last) {
            stuck += 2;
            if (stuck <= 20 || stuck % 30 == 0)
                plog("watchdog: main loop stuck %d s in %s (audio fill %u, underruns %u)",
                     stuck, phase_name[phase], wr - rd, st_underruns);
        } else {
            if (stuck) plog("watchdog: main loop moving again after %d s", stuck);
            stuck = 0;
        }
        last = beat;
    }
    return NULL;
}

/* ------------------------------------------------------------------ JIT probe */
/* The Lightrec dynarec needs memory it can write code into and then run. Check that the
 * PS4 allows that before the core tries it: map an RWX page, put "mov eax,42; ret" in it
 * and call it. A marker file is written first, so if the call itself crashes the app,
 * the next launch sees the marker and keeps the dynarec off. */
static bool jit_probe(void)
{
    char marker[300];
    path_in_save(marker, sizeof marker, "jit_probe.tmp");
    FILE *m = fopen(marker, "r");
    if (m) {
        fclose(m);
        plog("jit: previous probe crashed -> dynarec off (delete %s to retry)", marker);
        return false;
    }
    m = fopen(marker, "w");
    if (m) fclose(m);

    void *p = mmap(NULL, 0x4000, PROT_READ | PROT_WRITE | PROT_EXEC, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (p == MAP_FAILED) {
        plog("jit: mmap RWX failed (errno %d) -> dynarec off", errno);
        remove(marker);
        return false;
    }
    static const uint8_t code[] = { 0xB8, 42, 0, 0, 0, 0xC3 };   /* mov eax, 42 ; ret */
    memcpy(p, code, sizeof code);
    int r = ((int (*)(void))p)();
    munmap(p, 0x4000);
    remove(marker);
    plog("jit: RWX test returned %d -> dynarec %s", r, r == 42 ? "ON" : "off");
    return r == 42;
}

/* ------------------------------------------------------------------ fatal screen */
static void fatal(void)
{
    /* red screen = could not start; details are in log.txt */
    for (int b = 0; b < 2; b++)
        for (int i = 0; i < SCREEN_W * SCREEN_H; i++) fb[b][i] = 0xFF600000u;
    for (;;) video_flip();
}

/* ------------------------------------------------------------------ main */
int main(void)
{
    read_launch();
    mkdirs(save_dir);
    char lp[300];
    path_in_save(lp, sizeof lp, "log.txt");
    logf = fopen(lp, "w");
    plog("ps1-to-ps4 player start, game=%s", game_file);
    {   /* self-check for the stat fix in ps4fix.c */
        struct stat st;
        if (game_file[0] && stat(game_file, &st) == 0) plog("stat(%s) size=%lld", game_file, (long long)st.st_size);
    }

    /* speed settings (launch.txt can override any of them) */
    bool jit = jit_probe();
    const char *drc = opt_get("pcsx_rearmed_drc");
    if (!jit) opt_set("pcsx_rearmed_drc", "disabled", true);
    else if (!drc) opt_set("pcsx_rearmed_drc", "enabled", true);
    if (!opt_get("pcsx_rearmed_gpu_thread_rendering"))
        opt_set("pcsx_rearmed_gpu_thread_rendering", "enabled", true);
    {   /* graphics: HD SMOOTH by default; the in-game choice (graphics.txt) wins, then
         * ps4_graphics=original|smooth in launch.txt (ps4_hd=0 = original) */
        int m = GFX_SMOOTH;
        const char *h = opt_get("ps4_hd");
        if (h && !atoi(h)) m = GFX_ORIGINAL;
        const char *g = opt_get("ps4_graphics");
        char p[300], line[32] = "";
        path_in_save(p, sizeof p, "graphics.txt");
        FILE *f = fopen(p, "r");
        if (f) { if (fgets(line, sizeof line, f)) g = trim(line); fclose(f); }
        if (g) {
            for (int i = 0; i < GFX_N; i++) if (!strcmp(g, gfx_file[i])) m = i;
            if (!strcmp(g, "hd") || !strcmp(g, "hd3d")) m = GFX_SMOOTH;   /* older versions */
        }
        gfx_apply(m);
        opts_dirty = false;
    }
    plog("options: drc=%s gpu_thread=%s graphics=%s", opt_get("pcsx_rearmed_drc"),
         opt_get("pcsx_rearmed_gpu_thread_rendering"), gfx_name[gfx_mode]);

    if (video_init() != 0) { plog("video init failed"); return 1; }
    sceSystemServiceHideSplashScreen();
    pad_init();

    retro_set_environment(environ_cb);
    retro_set_video_refresh(video_cb);
    retro_set_audio_sample(audio_sample_cb);
    retro_set_audio_sample_batch(audio_batch_cb);
    retro_set_input_poll(input_poll_cb);
    retro_set_input_state(input_state_cb);
    retro_init();

    if (!game_file[0]) { plog("launch.txt missing or has no file="); fatal(); }
    struct retro_game_info gi = { .path = game_file };
    if (!retro_load_game(&gi)) { plog("retro_load_game failed"); fatal(); }

    const char *dev = opt_get("ps4_pad");
    if (dev && !strcmp(dev, "dualshock"))
        retro_set_controller_port_device(0, RETRO_DEVICE_SUBCLASS(RETRO_DEVICE_ANALOG, 1));

    struct retro_system_av_info av;
    memset(&av, 0, sizeof av);
    retro_get_system_av_info(&av);
    if (av.timing.sample_rate > 0) in_rate = av.timing.sample_rate;
    double fps = av.timing.fps > 0 ? av.timing.fps : 60.0;
    plog("av: %ux%u fps=%.3f rate=%.0f", av.geometry.base_width, av.geometry.base_height, fps, in_rate);

    sram_load();
    cheats_load();
    {   /* starting speed from launch.txt, e.g. ps4_speed=1.5 */
        const char *sp = opt_get("ps4_speed");
        if (sp) {
            double want = atof(sp);
            for (int i = 0; i < N_SPEEDS; i++)
                if (want > 0 && speeds[i] <= want + 0.01) speed_idx = i;
            game_speed = speeds[speed_idx];
            plog("speed %gx (launch.txt)", game_speed);
        }
    }
    audio_init();
    if (have_disk && disk.get_num_images && disk.get_num_images() > 1)
        osd(OSD_YELLOW, "DISC %u / %u", disk.get_image_index() + 1, disk.get_num_images());

    /* the TV runs at 60 Hz; PAL (50 fps) games run 5 of every 6 refreshes */
    double acc = 0;
    unsigned frames = 0;
    uint64_t perf_t0 = sceKernelGetProcessTime();
    pthread_t wd;
    pthread_create(&wd, NULL, watchdog, NULL);
    for (;;) {
        beat++;
        if (menu_open) {           /* game paused while the cheat menu is up */
            phase = PH_HOTKEYS;
            menu_frame();
            phase = PH_FLIP;
            video_flip();
            continue;
        }
        acc += fps / 59.94 * game_speed;
        if (acc > 4.0) acc = 4.0;          /* never queue up more than 4 frames */
        while (acc >= 1.0) {
            uint64_t t = sceKernelGetProcessTime();
            phase = PH_RUN;
            skip_draw = acc >= 2.0;        /* only the last frame of this refresh is drawn */
            retro_run();
            skip_draw = false;
            t = sceKernelGetProcessTime() - t;
            st_run_us += t;
            if (t > st_run_max) st_run_max = t;
            st_runs++;
            phase = PH_HOTKEYS;
            hotkeys();
            acc -= 1.0;
        }
        phase = PH_FLIP;
        video_flip();
        phase = PH_SRAM;
        if (++frames % 120 == 0) sram_flush();
        if (frames % 300 == 0) {   /* every ~5 s */
            uint64_t now = sceKernelGetProcessTime();
            double secs = (now - perf_t0) / 1e6;
            plog("perf: core %.1f fps, run avg %.2f ms max %.2f ms (draw avg %.2f max %.2f) | "
                 "audio in %.0f Hz peak %u, underruns %u, dropped %u, fill %u",
                 st_runs / secs, st_runs ? st_run_us / 1000.0 / st_runs : 0, st_run_max / 1000.0,
                 st_vid_n ? st_vid_us / 1000.0 / st_vid_n : 0, st_vid_max / 1000.0,
                 st_in_frames / secs, st_peak, st_underruns, st_dropped, wr - rd);
            st_vid_us = 0; st_vid_max = 0; st_vid_n = 0;
            perf_t0 = now;
            st_runs = 0; st_run_us = 0; st_run_max = 0; st_in_frames = 0; st_peak = 0;
            st_underruns = 0; st_dropped = 0;
        }
    }
    return 0;
}
