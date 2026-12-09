/* xBR 2x pixel-art upscaler (after Hyllian's xBR level 2 algorithm), XRGB8888.
 *
 * Each source pixel E becomes 2x2 output pixels. For every corner the filter looks at the
 * 5x5 neighbourhood, decides whether an edge runs diagonally through that corner (by
 * comparing colour differences along both diagonals) and, if so, blends the corner toward
 * the neighbour across the edge. Shallow and steep edges also blend the next pixel over,
 * so lines come out smooth instead of stair-stepped while flat areas stay sharp.
 *
 * xbr2x() can work on a band of rows so several threads can share a frame. */
#ifndef XBR_H
#define XBR_H
#include <stdint.h>
#include <stdlib.h>

/* colour difference in YUV, weighted like the reference filter (48:7:6) */
static inline int xbr_yuv(uint32_t c)
{
    int r = (c >> 16) & 255, g = (c >> 8) & 255, b = c & 255;
    int y = (299 * r + 587 * g + 114 * b) / 1000;
    int u = 128 + ((-169 * r - 331 * g + 500 * b) / 1000);
    int v = 128 + ((500 * r - 419 * g - 81 * b) / 1000);
    return (y << 16) | (u << 8) | v;
}

static inline int xbr_d(int a, int b)
{
    return 48 * abs(((a >> 16) & 255) - ((b >> 16) & 255)) +
           7 * abs(((a >> 8) & 255) - ((b >> 8) & 255)) +
           6 * abs((a & 255) - (b & 255));
}

#define XBR_EQ(a, b) (xbr_d(a, b) < 155)

/* mix a toward b by n/4 */
static inline uint32_t xbr_mix(uint32_t a, uint32_t b, int n)
{
    uint32_t rb = ((a & 0xFF00FF) * (4 - n) + (b & 0xFF00FF) * n) >> 2;
    uint32_t g = ((a & 0x00FF00) * (4 - n) + (b & 0x00FF00) * n) >> 2;
    return 0xFF000000u | (rb & 0xFF00FF) | (g & 0x00FF00);
}

/* One corner. Pixels are in the orientation of the bottom-right corner:
 * F right, H down, I down-right, C up-right, G down-left, D left, B up,
 * F4 two right, I4 two right one down, H5 two down, I5 two down one right.
 * Writes into *main (the corner) and, for shallow/steep edges, *left / *up. */
static inline void xbr_corner(uint32_t pE, uint32_t pF, uint32_t pH,
                              int E, int F, int H, int I, int C, int G, int D, int B,
                              int F4, int I4, int H5, int I5,
                              uint32_t *main, uint32_t *left, uint32_t *up)
{
    if (E == F || E == H) return;
    int e = xbr_d(E, C) + xbr_d(E, G) + xbr_d(I, F4) + xbr_d(I, H5) + 4 * xbr_d(H, F);
    int i = xbr_d(H, D) + xbr_d(H, I5) + xbr_d(F, I4) + xbr_d(F, B) + 4 * xbr_d(E, I);
    if (e >= i) return;
    if (!((!XBR_EQ(F, B) && !XBR_EQ(H, D)) || (XBR_EQ(E, I) && (!XBR_EQ(F, I4) && !XBR_EQ(H, I5))) ||
          XBR_EQ(E, G) || XBR_EQ(E, C)))
        return;
    uint32_t px = xbr_d(E, F) <= xbr_d(E, H) ? pF : pH;
    int ke = xbr_d(F, G), ki = xbr_d(H, C);
    int shallow = ke * 2 <= ki && E != G && D != G;
    int steep = ki * 2 <= ke && E != C && B != C;
    if (shallow && steep) {
        *main = xbr_mix(pE, px, 3);
        *left = xbr_mix(pE, px, 1);
        *up = xbr_mix(pE, px, 1);
    } else if (shallow) {
        *main = xbr_mix(pE, px, 3);
        *left = xbr_mix(pE, px, 1);
    } else if (steep) {
        *main = xbr_mix(pE, px, 3);
        *up = xbr_mix(pE, px, 1);
    } else {
        *main = xbr_mix(pE, px, 2);
    }
}

/* src: w x h XRGB, stride in pixels; yuv: same size, filled by xbr_prepare;
 * dst: (2w) x (2h), stride dstride. Processes source rows y0..y1-1. */
static void xbr_prepare(const uint32_t *src, int w, int h, int stride, int *yuv, int y0, int y1)
{
    for (int y = y0; y < y1; y++)
        for (int x = 0; x < w; x++) yuv[y * w + x] = xbr_yuv(src[y * stride + x]);
    (void)h;
}

static void xbr2x(const uint32_t *src, const int *yuv, int w, int h, int stride,
                  uint32_t *dst, int dstride, int y0, int y1)
{
#define CX(x) ((x) < 0 ? 0 : (x) >= w ? w - 1 : (x))
#define CY(y) ((y) < 0 ? 0 : (y) >= h ? h - 1 : (y))
#define P(dx, dy) src[CY(y + (dy)) * stride + CX(x + (dx))]
#define Y(dx, dy) yuv[CY(y + (dy)) * w + CX(x + (dx))]
    for (int y = y0; y < y1; y++) {
        uint32_t *o0 = dst + (size_t)(2 * y) * dstride, *o1 = o0 + dstride;
        for (int x = 0; x < w; x++) {
            uint32_t pE = P(0, 0);
            uint32_t n0 = pE, n1 = pE, n2 = pE, n3 = pE;
            int E = Y(0, 0);
            int A = Y(-1, -1), B = Y(0, -1), C = Y(1, -1);
            int D = Y(-1, 0), F = Y(1, 0);
            int G = Y(-1, 1), H = Y(0, 1), I = Y(1, 1);
            /* quick exit: flat area */
            if (!(E == A && E == B && E == C && E == D && E == F && E == G && E == H && E == I)) {
                int A1 = Y(-1, -2), B1 = Y(0, -2), C1 = Y(1, -2);
                int A0 = Y(-2, -1), C4 = Y(2, -1);
                int D0 = Y(-2, 0), F4 = Y(2, 0);
                int G0 = Y(-2, 1), I4 = Y(2, 1);
                int G5 = Y(-1, 2), H5 = Y(0, 2), I5 = Y(1, 2);
                uint32_t pB = P(0, -1), pD = P(-1, 0), pF = P(1, 0), pH = P(0, 1);
                /* bottom-right, top-right, top-left, bottom-left */
                xbr_corner(pE, pF, pH, E, F, H, I, C, G, D, B, F4, I4, H5, I5, &n3, &n2, &n1);
                xbr_corner(pE, pB, pF, E, B, F, C, A, I, H, D, B1, C1, F4, C4, &n1, &n3, &n0);
                xbr_corner(pE, pD, pB, E, D, B, A, G, C, F, H, D0, A0, B1, A1, &n0, &n1, &n2);
                xbr_corner(pE, pH, pD, E, H, D, G, I, A, B, F, H5, G5, D0, G0, &n2, &n0, &n3);
            }
            o0[2 * x] = n0; o0[2 * x + 1] = n1;
            o1[2 * x] = n2; o1[2 * x + 1] = n3;
        }
    }
#undef CX
#undef CY
#undef P
#undef Y
}
#endif
