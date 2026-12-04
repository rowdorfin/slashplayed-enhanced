// Host cost of the diagnostics. The runtime's optimization level is -O1, so
// this benchmark builds without sanitizers, like bench_bc1_compact.c.
#define _POSIX_C_SOURCE 199309L
#include "spbceligibility.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { Side = 256, SideBlocks = Side / 4, Blocks = SideBlocks * SideBlocks, Iterations = 200 };

static double now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

static double run(unsigned long format, unsigned sampleEvery, uint8_t *data) {
    SPBCEligibility stats;
    SPBCEligibilityInit(&stats);
    SPBCEligibilityEnable(&stats, sampleEvery);
    SPBCEligibilityTexture texture;
    SPBCEligibilityBegin(&stats, &texture, format, 2, Side, Side, 1, 1, 1, 1);
    double start = now();
    for (unsigned i = 0; i < Iterations; i++)
        SPBCEligibilityBlocks(&stats, &texture, data, SideBlocks * 16, 0, 0, Side, Side, 0, 0);
    double elapsed = now() - start;
    char line[512];
    SPBCEligibilityLog(&stats, line, sizeof line);
    if (!strstr(line, "sample=")) abort();
    return elapsed / ((double)Iterations * Blocks);
}

int main(void) {
    uint8_t *data = malloc((size_t)Blocks * 16);
    if (!data) return 1;
    memset(data, 0xff, (size_t)Blocks * 16);
    for (size_t i = 0; i < Blocks; i++) { // BC3: a0 = a1 = 255, opaque
        memset(data + i * 16, 0xff, 2);
    }

    SPBCEligibility disabled;
    SPBCEligibilityInit(&disabled);
    SPBCEligibilityTexture texture;
    memset(&texture, 0, sizeof texture);
    double start = now();
    for (unsigned i = 0; i < Iterations; i++)
        SPBCEligibilityBlocks(&disabled, &texture, data, SideBlocks * 16, 0, 0, Side, Side, 0, 0);
    double disabledNs = (now() - start) / Iterations;

    // Warm the caches, then measure.
    (void)run(132, 1, data);
    double bc2Every1 = run(132, 1, data);
    double bc2Every8 = run(132, 8, data);
    double bc3Every1 = run(134, 1, data);

    printf("SP_BC_ELIG bench blocks=%u iterations=%u bc2Every1NsPerBlock=%.2f "
           "bc2Every8NsPerBlock=%.2f bc3Every1NsPerBlock=%.2f disabledNsPerCall=%.2f\n",
           (unsigned)Blocks, (unsigned)Iterations, bc2Every1, bc2Every8, bc3Every1, disabledNs);
    free(data);
    return 0;
}
