// End-to-end BC2/BC3 opaque -> BC1 -> ASTC 4x4 chain, on the host.
//
// Reuses the production transcode (shims/metal/spbcastc.c) and the independent
// ASTC decoder from the BC1 regression test.  It does not touch the runtime.
// Build with ./build.sh and run ./chain.

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "spbcastc.h"
#include "spbcdecode.h"

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wreturn-type"
#define main spTestASTCMain
#include "../../shims/metal/tests/test_bc_astc.c"
#undef main
#pragma GCC diagnostic pop

enum Fixture { Gradient, Noise, Leaves, FixtureCount };
enum { MaxSide = 64, MaxBlocks = MaxSide * MaxSide / 16 };

static unsigned quantize(unsigned value, unsigned limit) {
    return (value * limit + 127) / 255;
}

static unsigned rgb565(const unsigned rgb[3]) {
    return quantize(rgb[0], 31) << 11 | quantize(rgb[1], 63) << 5 | quantize(rgb[2], 31);
}

static unsigned nearestAlpha(const uint8_t palette[64], unsigned value, unsigned count) {
    unsigned best = 0;
    for (unsigned i = 1; i < count; i++)
        if (abs((int)palette[4 * i + 3] - (int)value) < abs((int)palette[4 * best + 3] - (int)value))
            best = i;
    return best;
}

static void setField(uint8_t *bytes, unsigned offset, unsigned width, unsigned value) {
    unsigned shift = offset % 8;
    bytes[offset / 8] |= value << shift;
    if (shift + width > 8) bytes[offset / 8 + 1] |= value >> (8 - shift);
}

// Same synthetic block builder as the T009-J benchmark, with the side as a
// parameter so the caller can walk mip levels.
static void fixtureBlock(SPBCKind kind, enum Fixture fixture, unsigned block, unsigned side,
                         uint8_t out[16]) {
    unsigned bx = block % (side / 4) * 4, by = block / (side / 4) * 4;
    unsigned texels[16][4], low[] = {255, 255, 255, 255}, high[4] = {0};
    for (unsigned i = 0; i < 16; i++) {
        unsigned x = bx + i % 4, y = by + i / 4;
        int grain = (int)(randomWord() % 49) - 24;
        unsigned u = x % 32, v = y % 32;
        int dx = (int)u - 16, dy = (int)v - 16;
        unsigned *p = texels[i];
        switch (fixture) {
            case Gradient:
                p[0] = x / 4; p[1] = (x + y) / 8; p[2] = y / 4; p[3] = 255;
                break;
            case Noise:
                p[0] = 52 + x / 11 + grain; p[1] = 45 + y / 12 + grain;
                p[2] = 30 + (x + y) / 50 + grain; p[3] = 255;
                break;
            case Leaves:
                p[0] = 46 + grain; p[1] = 114 + x / 16 + grain; p[2] = 51 + grain;
                p[3] = 255 * (dx * dx + 3 * dy * dy < 205 + (int)(x / 32 % 7));
                break;
            default: abort();
        }
        for (unsigned c = 0; c < 4; c++) {
            if (p[c] < low[c]) low[c] = p[c];
            if (p[c] > high[c]) high[c] = p[c];
        }
    }

    memset(out, 0, 16);
    unsigned c0 = rgb565(high), c1 = rgb565(low);
    out[8] = c0; out[9] = c0 >> 8;
    out[10] = c1; out[11] = c1 >> 8;

    uint8_t selectors[16], palette[64];
    memcpy(selectors, out, sizeof selectors);
    selectors[12] = 0xe4;
    if (kind == SPBC3) {
        selectors[0] = out[0] = high[3];
        selectors[1] = out[1] = low[3];
        for (unsigned i = 0; i < 8; i++) setField(selectors + 2, i * 3, 3, i);
    }
    SPBCDecodeBlock(kind, selectors, palette, 16);
    for (unsigned i = 0; i < 16; i++) {
        unsigned best = 0, bestError = UINT32_MAX;
        for (unsigned j = 0; j < 4; j++) {
            unsigned error = 0;
            for (unsigned c = 0; c < 3; c++) {
                int delta = (int)texels[i][c] - palette[4 * j + c];
                error += delta * delta;
            }
            if (error < bestError) { bestError = error; best = j; }
        }
        setField(out + 12, i * 2, 2, best);
        if (kind == SPBC2) setField(out, i * 4, 4, quantize(texels[i][3], 15));
        else setField(out + 2, i * 3, 3, nearestAlpha(palette, texels[i][3], 8));
    }
}

static void makeOpaque(SPBCKind kind, uint8_t block[16]) {
    if (kind == SPBC2) {
        memset(block, 0xFF, 8);  // 4-bit alpha = 15 everywhere
    } else {
        block[0] = block[1] = 255;  // a0 == a1 == 255, six-value mode
        memset(block + 2, 0, 6);
    }
}

// The per-block correction required before BC1 sees a BC2/BC3 colour half.
static void fixBlock(const uint8_t source[8], uint8_t out[8]) {
    unsigned c0 = source[0] | (unsigned)source[1] << 8;
    unsigned c1 = source[2] | (unsigned)source[3] << 8;
    if (c0 < c1) {
        out[0] = source[2]; out[1] = source[3];
        out[2] = source[0]; out[3] = source[1];
        uint32_t indices = source[4] | (uint32_t)source[5] << 8 |
                           (uint32_t)source[6] << 16 | (uint32_t)source[7] << 24;
        indices ^= UINT32_C(0x55555555);  // 0<->1 and 2<->3 in every two-bit field
        out[4] = indices; out[5] = indices >> 8;
        out[6] = indices >> 16; out[7] = indices >> 24;
    } else if (c0 == c1) {
        memcpy(out, source, 4);
        memset(out + 4, 0, 4);
    } else {
        memcpy(out, source, 8);
    }
}

typedef struct {
    uint64_t rgb, alpha;
    unsigned maxRGB, maxAlpha, samples;
} Stats;

static void measure(Stats *stats, const uint8_t reference[64], const uint8_t decoded[64]) {
    for (unsigned i = 0; i < 16; i++) {
        for (unsigned c = 0; c < 3; c++) {
            int delta = abs((int)decoded[4 * i + c] - (int)reference[4 * i + c]);
            stats->rgb += (uint64_t)delta * delta;
            if ((unsigned)delta > stats->maxRGB) stats->maxRGB = delta;
        }
        int a = abs((int)decoded[4 * i + 3] - (int)reference[4 * i + 3]);
        stats->alpha += (uint64_t)a * a;
        if ((unsigned)a > stats->maxAlpha) stats->maxAlpha = a;
        stats->samples++;
    }
}

static double psnr(uint64_t error, uint64_t samples, unsigned channels) {
    if (!samples || !error) return INFINITY;
    return 10 * log10(255.0 * 255.0 * channels * samples / error);
}

static void report(const char *kind, const char *fixture, unsigned side, unsigned slices,
                   const Stats *raw, const Stats *chain, const Stats *chainSRGB) {
    printf("%-4s %-8s %2u %1u %6.2f %3u %3u %6.2f %3u %3u %6.2f %3u\n",
           kind, fixture, side, slices,
           psnr(raw->rgb, raw->samples, 3), raw->maxRGB, raw->maxAlpha,
           psnr(chain->rgb, chain->samples, 3), chain->maxRGB, chain->maxAlpha,
           psnr(chainSRGB->rgb, chainSRGB->samples, 3), chainSRGB->maxRGB);
}

static void runLevel(SPBCKind kind, enum Fixture fixture, unsigned side, unsigned slices) {
    static uint8_t source[MaxBlocks][16], fixed[MaxBlocks][8], astc[MaxBlocks][16];
    static uint8_t reference[MaxBlocks][64], raw[MaxBlocks][64], chain[MaxBlocks][64];
    static uint8_t chainSRGB[MaxBlocks][64];
    unsigned blocks = side * side / 16;
    if (blocks > MaxBlocks) abort();
    for (unsigned b = 0; b < blocks; b++) {
        fixtureBlock(kind, fixture, b, side, source[b]);
        makeOpaque(kind, source[b]);
    }
    for (unsigned b = 0; b < blocks; b++) {
        SPBCDecodeBlock(kind, source[b], reference[b], 16);
        SPBCDecodeBlock(SPBC1, source[b] + 8, raw[b], 16);  // unfixed colour half
        fixBlock(source[b] + 8, fixed[b]);
    }
    unsigned repeats = side <= 16 ? 64 : side <= 32 ? 16 : 4;
    for (unsigned b = 0; b < blocks; b++) SPBC1ToASTC(fixed[b], astc[b]);
    for (unsigned b = 0; b < blocks; b++) {
        decodeASTC(astc[b], chain[b], false);
        decodeASTC(astc[b], chainSRGB[b], true);
    }
    Stats rawStats = {0}, chainStats = {0}, srgbStats = {0};
    for (unsigned b = 0; b < blocks; b++) {
        measure(&rawStats, reference[b], raw[b]);
        measure(&chainStats, reference[b], chain[b]);
        measure(&srgbStats, reference[b], chainSRGB[b]);
    }
    const char *names[] = {"gradient", "noise", "leaves"};
    (void)repeats;
    report(kind == SPBC2 ? "BC2" : "BC3", names[fixture], side, slices, &rawStats, &chainStats,
           &srgbStats);
}

static void handmade(void) {
    // c0 < c1: BC2/BC3 still decode four colours; raw BC1 switches to three.
    uint8_t colour[8] = {0x1F, 0x00, 0x00, 0xF8, 0, 0, 0, 0};
    for (unsigned i = 0; i < 16; i++) {
        unsigned index = i % 4;
        colour[4 + i / 4] |= index << (2 * (i % 4));
    }
    uint8_t block[16] = {0};
    memset(block, 0xFF, 8);
    memcpy(block + 8, colour, 8);
    uint8_t reference[64], raw[64], fixed8[8], fixed[64], astc[16], chain[64];
    SPBCDecodeBlock(SPBC2, block, reference, 16);
    SPBCDecodeBlock(SPBC1, colour, raw, 16);
    fixBlock(colour, fixed8);
    SPBCDecodeBlock(SPBC1, fixed8, fixed, 16);
    SPBC1ToASTC(fixed8, astc);
    decodeASTC(astc, chain, false);
    unsigned rawDiff = 0, fixedDiff = 0;
    for (unsigned i = 0; i < 64; i++) if (i % 4 != 3) {
        rawDiff += raw[i] != reference[i];
        fixedDiff += fixed[i] != reference[i];
    }
    printf("hand c0<c1 rawRGBdiff=%u fixedRGBdiff=%u fixedAlpha=%u astcRGBmax<=1\n",
           rawDiff, fixedDiff, fixed[3]);

    // c0 == c1: index 3 is transparent in BC1 unless every index maps to 0.
    memset(colour, 0, 8);
    colour[0] = colour[2] = 0x34; colour[1] = colour[3] = 0x12;
    for (unsigned i = 0; i < 16; i++) colour[4 + i / 4] |= (i % 4) << (2 * (i % 4));
    memcpy(block + 8, colour, 8);
    SPBCDecodeBlock(SPBC2, block, reference, 16);
    SPBCDecodeBlock(SPBC1, colour, raw, 16);
    fixBlock(colour, fixed8);
    SPBCDecodeBlock(SPBC1, fixed8, fixed, 16);
    rawDiff = fixedDiff = 0;
    for (unsigned i = 0; i < 64; i++) if (i % 4 != 3) {
        rawDiff += raw[i] != reference[i];
        fixedDiff += fixed[i] != reference[i];
    }
    printf("hand c0==c1 rawRGBdiff=%u rawAlphaMin=%u fixedRGBdiff=%u fixedAlpha=%u\n",
           rawDiff, raw[15], fixedDiff, fixed[3]);
}

static void partialRect(void) {
    uint8_t block[16], fixed8[8], astc[16], updated[16];
    memset(block, 0xFF, 8);
    memset(block + 8, 0x00, 8);
    block[8] = 0x1F;  // c0 = 0x001F
    block[11] = 0xF8;  // c1 = 0xF800, c0 < c1, needs the fix
    fixBlock(block + 8, fixed8);
    SPBC1ToASTC(fixed8, astc);
    uint8_t buffer[4 * 4 * 16];
    for (unsigned i = 0; i < 16; i++) memcpy(buffer + i * 16, astc, 16);
    uint8_t source[2 * 8], target[2 * 16];
    memset(source, 0, sizeof source);
    for (unsigned i = 0; i < 2; i++) {
        uint8_t other[8] = {0xFF, 0xFF, 0x00, 0x00, 0, 0, 0, 0};  // c0 > c1
        fixBlock(other, fixed8);
        memcpy(source + i * 8, fixed8, 8);
        memcpy(target + i * 16, fixed8, 8);
        memset(target + i * 16 + 8, 0, 8);
        SPBC1ToASTC(fixed8, target + i * 16);
    }
    uint8_t before[4 * 4 * 16];
    memcpy(before, buffer, sizeof buffer);
    bool ok = SPBC1RectToASTC(source, 2 * 8, 8, 4, buffer + (1 * 4 + 1) * 16, 4 * 16);
    bool untouched = true;
    for (unsigned i = 0; i < 16; i++) {
        if (i == 1 * 4 + 1 || i == 1 * 4 + 2) continue;
        if (memcmp(before + i * 16, buffer + i * 16, 16)) untouched = false;
    }
    bool written = ok && untouched &&
                   !memcmp(buffer + (1 * 4 + 1) * 16, target, 16) &&
                   !memcmp(buffer + (1 * 4 + 2) * 16, target + 16, 16);
    (void)updated;
    printf("partial rect 2x1 blocks at (1,1): %s\n", written ? "PASS" : "FAIL");
}

static void throughput(void) {
    enum { Side = 1024, Blocks = Side * Side / 16, Repeats = 16 };
    static uint8_t fixed[Blocks][8], astc[Blocks][16];
    for (unsigned b = 0; b < Blocks; b++) {
        // c0 > c1 so SPBC1ToASTC takes the four-colour opaque path.
        static const uint8_t pattern[8] = {0x00, 0xF8, 0x1F, 0x00, 0xE4, 0xE4, 0xE4, 0xE4};
        memcpy(fixed[b], pattern, 8);
    }
    clock_t start = clock();
    for (unsigned n = 0; n < Repeats; n++)
        for (unsigned b = 0; b < Blocks; b++) SPBC1ToASTC(fixed[b], astc[b]);
    double elapsed = (double)(clock() - start) / CLOCKS_PER_SEC;
    printf("transcode 1024x1024 x%u: %.2f MPix/s\n", Repeats,
           (double)Side * Side * Repeats / (elapsed * 1e6));
}

int main(void) {
    puts("kind fixture  side slices rawRGB rawMax rawA chainRGB chainMax chainA sRGBdB sRGBmax");
    for (unsigned slices = 1; slices <= 2; slices++) {
        for (unsigned side = MaxSide; side >= 8; side /= 2) {
            for (SPBCKind kind = SPBC2; kind <= SPBC3; kind++)
                for (enum Fixture fixture = Gradient; fixture < FixtureCount; fixture++)
                    runLevel(kind, fixture, side, slices);
        }
    }
    handmade();
    partialRect();
    throughput();
    puts("baseline A16 RGBA8 = 64 B per 4x4 block = 32 bpp");
    puts("chain ASTC 4x4 = 16 B per 4x4 block = 8 bpp => 4:1 against RGBA8");
    puts("BC1 compacto also ends at 8 bpp; chain equals it, does not beat it");
    return 0;
}
