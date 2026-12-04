// Synthetic model of the BC fallback's staging path, without Metal.
//
// The "current" policy reproduces spbcfallback.m: a copy enumerates tiles with
// a 4 MiB limit (SPBCTileLimit); one shared buffer holds the whole copy only
// when it has more than one tile and fits in 4 MiB (SPBCStagingPackTiles);
// otherwise every tile gets its own buffer. Every buffer lives until the
// command buffer's completion handler runs.
//
// The candidate is one arena per command buffer: copies smaller than 64 KiB
// are sub-allocated at 256-byte aligned offsets in fixed-size chunks (64 KiB,
// 256 KiB, or 1 MiB here), a new chunk opens when the current one is full, and
// every chunk is released at that command buffer's completion. Larger copies
// keep today's path. Chunk capacity, not just the bytes used in it, is what
// the model counts against the 128 MiB staging limit.
//
// The upload mix is synthetic but calibrated to the Ventobravo session
// (2342af8): 19,908 buffers below 64 KiB, mean upload 49,279 B, largest batch
// 64,933,536 B with 1,382 uploads. The allocator's padding in the current
// policy is modelled with a 256-byte alignment, which is conservative: the log
// shows 1,656,032 B of padding over 19,908 small allocations (83 B each),
// while this alignment yields ~128 B each. Any padding saving measured here is
// therefore an upper bound. Model times are host bookkeeping, not Metal
// allocation cost.
//
// No Metal, no Darwin headers: build with `cc -O2 stagingmodel.c`.
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

enum {
    SPBCHostUploads = 20000,
    SPBCHostTileLimit = 4 * 1024 * 1024,
    SPBCHostSmall = 64 * 1024,
    SPBCHostAllocAlignment = 256,
    SPBCHostUploadLag = 2,  // frames between commit and GPU completion
    SPBCHostFrames = 256,
    SPBCHostLimit = 128 * 1024 * 1024,
};

typedef struct {
    uint64_t bytes;
    uint32_t tiles;
} SPBCHostUpload;

typedef struct {
    uint32_t start, count;
} SPBCHostBatch;

typedef struct {
    uint64_t allocations, bytes, padding, limitHits;
    uint64_t peakPending, peakReserved;
    double ms;
} SPBCHostStats;

static uint64_t spBCHostState;

// xorshift64*: deterministic on every platform, fixed seed below.
static uint32_t spBCHostNext(void) {
    spBCHostState ^= spBCHostState >> 12;
    spBCHostState ^= spBCHostState << 25;
    spBCHostState ^= spBCHostState >> 27;
    return (uint32_t)((spBCHostState * 0x2545f4914f6cdd1dULL) >> 32);
}

static uint32_t spBCHostBelow(uint32_t limit) { return spBCHostNext() % limit; }

static uint64_t spBCHostAlign(uint64_t bytes, uint64_t alignment) {
    return (bytes + alignment - 1) / alignment * alignment;
}

static uint32_t spBCHostTiles(uint64_t bytes) {
    return (uint32_t)((bytes + SPBCHostTileLimit - 1) / SPBCHostTileLimit);
}

// One upload's byte count and its tile count. Non-volume copies are one tile
// unless they exceed the 4 MiB tile limit; volume copies (many slices) stay
// small but enumerate one tile per slice, which is the path that packing
// exists for.
static SPBCHostUpload spBCHostUploadAt(void) {
    SPBCHostUpload upload = {0};
    uint32_t pick = spBCHostBelow(1000000);
    if (pick < 10000) {
        upload.tiles = 4 + spBCHostBelow(13);
        uint64_t slice = 512 + spBCHostBelow(1536);
        upload.bytes = slice * upload.tiles;
        return upload;
    }
    uint64_t bytes;
    uint32_t bucket = spBCHostBelow(1000000);
    if (bucket < 945000) {
        bytes = 4096 + spBCHostBelow(61440);
    } else if (bucket < 991000) {
        bytes = 65536 + spBCHostBelow(196608);
    } else if (bucket < 999500) {
        bytes = 262144 + spBCHostBelow(786432);
    } else {
        bytes = SPBCHostTileLimit + spBCHostBelow(SPBCHostTileLimit);
    }
    upload.bytes = bytes;
    upload.tiles = spBCHostTiles(bytes);
    return upload;
}

static bool spBCHostPacks(uint64_t bytes, uint32_t tiles) {
    return tiles > 1 && bytes <= SPBCHostTileLimit;
}

static uint64_t spBCHostPeak(uint64_t *peak, uint64_t value) {
    if (value > *peak) *peak = value;
    return value;
}

// Charge one buffer of `bytes`, returning its allocated size. Padding is the
// difference from the request, as spBCTrackStaging records it.
static uint64_t spBCHostCharge(SPBCHostStats *stats, uint64_t bytes) {
    uint64_t allocated = spBCHostAlign(bytes, SPBCHostAllocAlignment);
    stats->allocations++;
    stats->padding += allocated - bytes;
    return allocated;
}

// Model one copy the way stageUpload encodes it today: reserve the whole
// payload, allocate the buffer(s), and release them at completion.
static uint64_t spBCHostStageCurrent(const SPBCHostUpload *upload, SPBCHostStats *stats) {
    if (spBCHostPacks(upload->bytes, upload->tiles)) return spBCHostCharge(stats, upload->bytes);
    uint64_t remaining = upload->bytes, allocated = 0;
    // Tiles are equal parts of the payload here; the real split follows the
    // texture's row limit, which only changes individual padding bytes.
    for (uint32_t i = 0; i < upload->tiles; i++) {
        uint32_t left = upload->tiles - i;
        uint64_t part = remaining / left + (remaining % left ? 1 : 0);
        allocated += spBCHostCharge(stats, part);
        remaining -= part;
    }
    return allocated;
}

static void spBCHostRunCurrent(const SPBCHostUpload *uploads, const SPBCHostBatch *batches,
                               size_t frames, uint64_t chunk, SPBCHostStats *stats) {
    (void)chunk;
    uint64_t inFlight[SPBCHostUploadLag] = {0};
    for (size_t f = 0; f < frames; f++) {
        inFlight[f % SPBCHostUploadLag] = 0;
        uint64_t pending = 0;
        const SPBCHostBatch *batch = &batches[f];
        for (uint32_t i = 0; i < batch->count; i++) {
            const SPBCHostUpload *upload = &uploads[batch->start + i];
            stats->bytes += upload->bytes;
            pending += spBCHostStageCurrent(upload, stats);
            spBCHostPeak(&stats->peakPending, pending);
        }
        inFlight[f % SPBCHostUploadLag] = pending;
        uint64_t reserved = 0;
        for (unsigned lag = 0; lag < SPBCHostUploadLag; lag++) reserved += inFlight[lag];
        spBCHostPeak(&stats->peakReserved, reserved);
        if (reserved > SPBCHostLimit) stats->limitHits++;
    }
}

static void spBCHostRunArena(const SPBCHostUpload *uploads, const SPBCHostBatch *batches,
                             size_t frames, uint64_t chunk, SPBCHostStats *stats) {    uint64_t inFlight[SPBCHostUploadLag] = {0};
    for (size_t f = 0; f < frames; f++) {
        inFlight[f % SPBCHostUploadLag] = 0;
        // The arena opens chunks on demand; `used` advances by the aligned
        // need, so the gaps between copies are part of the chunk's bytes.
        uint64_t capacity = 0, used = 0, large = 0;
        bool haveChunk = false;
        const SPBCHostBatch *batch = &batches[f];
        for (uint32_t i = 0; i < batch->count; i++) {
            const SPBCHostUpload *upload = &uploads[batch->start + i];
            stats->bytes += upload->bytes;
            if (upload->bytes < SPBCHostSmall) {
                uint64_t need = spBCHostAlign(upload->bytes, SPBCHostAllocAlignment);
                if (haveChunk && used + need > chunk) {
                    stats->padding += chunk - used;
                    haveChunk = false;
                }
                if (!haveChunk) {
                    // Chunk capacity is charged as soon as it is allocated,
                    // not as its copies fill it: the address space is taken.
                    capacity += chunk;
                    stats->allocations++;
                    used = 0;
                    haveChunk = true;
                }
                used += need;
            } else {
                large += spBCHostStageCurrent(upload, stats);
            }
            spBCHostPeak(&stats->peakPending, capacity + large);
        }
        if (haveChunk) stats->padding += chunk - used;
        inFlight[f % SPBCHostUploadLag] = capacity + large;
        uint64_t reserved = 0;
        for (unsigned lag = 0; lag < SPBCHostUploadLag; lag++) reserved += inFlight[lag];
        spBCHostPeak(&stats->peakReserved, reserved);
        if (reserved > SPBCHostLimit) stats->limitHits++;
    }
}

static void spBCHostReport(const char *name, const SPBCHostStats *stats, uint64_t baseline,
                           size_t uploads) {
    double reduction = baseline ? 100.0 * (double)(baseline - stats->allocations) / (double)baseline : 0;
    printf("%-12s %10" PRIu64 " %8.1f%% %14" PRIu64 " %10" PRIu64 " %12" PRIu64
           " %12" PRIu64 " %7" PRIu64 " %8.3f\n",
           name, stats->allocations, reduction, stats->bytes, stats->padding,
           stats->peakPending, stats->peakReserved, stats->limitHits, stats->ms);
    (void)uploads;
}

typedef void (*SPBCHostRun)(const SPBCHostUpload *, const SPBCHostBatch *, size_t, uint64_t,
                            SPBCHostStats *);

// Median of a few runs would need sorting; the minimum is enough to keep the
// clock's granularity from dominating a ~0.1 ms model.
static void spBCHostBench(SPBCHostRun run, uint64_t chunk, const SPBCHostUpload *uploads,
                          const SPBCHostBatch *batches, size_t frames, SPBCHostStats *out) {
    double best = 0;
    for (int i = 0; i < 5; i++) {
        SPBCHostStats stats = {0};
        clock_t start = clock();
        run(uploads, batches, frames, chunk, &stats);
        double ms = 1000.0 * (double)(clock() - start) / CLOCKS_PER_SEC;
        if (!i || ms < best) best = ms;
        *out = stats;
    }
    out->ms = best;
}

int main(void) {
    SPBCHostUpload *uploads = calloc(SPBCHostUploads, sizeof *uploads);
    SPBCHostBatch *batches = calloc(SPBCHostFrames, sizeof *batches);
    if (!uploads || !batches) return 1;
    spBCHostState = 0x5bc5a16a11c0de01ULL;
    for (size_t i = 0; i < SPBCHostUploads; i++) uploads[i] = spBCHostUploadAt();

    // Batch plan: mostly small frames, a few large ones, matching the
    // 1,382-upload / 64.9 MiB batch in the log. Every policy sees the same one.
    size_t frames = 0, cursor = 0;
    while (cursor < SPBCHostUploads && frames < SPBCHostFrames) {
        uint32_t batch;
        uint32_t kind = spBCHostBelow(100);
        if (kind < 85) batch = 12 + spBCHostBelow(100);
        else if (kind < 97) batch = 120 + spBCHostBelow(280);
        else batch = 500 + spBCHostBelow(900);
        if (batch > SPBCHostUploads - cursor) batch = (uint32_t)(SPBCHostUploads - cursor);
        batches[frames++] = (SPBCHostBatch){(uint32_t)cursor, batch};
        cursor += batch;
    }

    SPBCHostStats current = {0}, arena64 = {0}, arena256 = {0}, arena1024 = {0};
    spBCHostBench(spBCHostRunCurrent, 0, uploads, batches, frames, &current);
    spBCHostBench(spBCHostRunArena, 64 * 1024, uploads, batches, frames, &arena64);
    spBCHostBench(spBCHostRunArena, 256 * 1024, uploads, batches, frames, &arena256);
    spBCHostBench(spBCHostRunArena, 1024 * 1024, uploads, batches, frames, &arena1024);

    uint64_t sumBytes = 0;
    for (size_t i = 0; i < SPBCHostUploads; i++) sumBytes += uploads[i].bytes;
    printf("uploads=%zu frames=%zu meanUploadBytes=%" PRIu64 "\n", cursor, frames,
           sumBytes / cursor);
    printf("%-12s %10s %9s %14s %10s %12s %12s %9s %8s\n", "policy", "allocs", "reduction",
           "bytesCopied", "padding", "peakPending", "peakReserved", "limitHits", "ms");
    spBCHostReport("current", &current, current.allocations, cursor);
    spBCHostReport("arena-64KiB", &arena64, current.allocations, cursor);
    spBCHostReport("arena-256KiB", &arena256, current.allocations, cursor);
    spBCHostReport("arena-1MiB", &arena1024, current.allocations, cursor);
    free(uploads);
    free(batches);
    return 0;
}
