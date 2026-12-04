// derived from Tolkara (MIT), Copyright (c) 2026 Vasilii Kharitonov and the Tolkara contributors
// SPDX-License-Identifier: MIT

#include "spbceligibility.h"
#include "spbclayout.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

// BC3 alpha interpolation, copied from spbcdecode.c:130-145 so classification
// matches what the fallback would decode. Sevenths and fifths are taken in
// 64ths, as Apple GPUs do.
static const uint8_t spBCEligibilitySevenths[6] = {9, 18, 27, 37, 46, 55};
static const uint8_t spBCEligibilityFifths[4] = {13, 26, 38, 51};

SPBCAlphaClass SPBC2BlockAlpha(const uint8_t block[16]) {
    bool opaque = true, binary = true;
    for (unsigned i = 0; i < 8; i++) {
        unsigned low = block[i] & 15, high = block[i] >> 4;
        if (low != 15 || high != 15) opaque = false;
        if ((low != 0 && low != 15) || (high != 0 && high != 15)) binary = false;
    }
    if (opaque) return SPBCAlphaOpaque;
    return binary ? SPBCAlphaBinary : SPBCAlphaGraded;
}

SPBCAlphaClass SPBC3BlockAlpha(const uint8_t block[16]) {
    unsigned a0 = block[0], a1 = block[1];
    uint8_t palette[8] = {(uint8_t)a0, (uint8_t)a1};
    if (a0 > a1) {
        for (unsigned i = 0; i < 6; i++)
            palette[i + 2] = (uint8_t)(((64u - spBCEligibilitySevenths[i]) * a0 +
                                        spBCEligibilitySevenths[i] * a1 + 32) >> 6);
    } else {
        for (unsigned i = 0; i < 4; i++)
            palette[i + 2] = (uint8_t)(((64u - spBCEligibilityFifths[i]) * a0 +
                                        spBCEligibilityFifths[i] * a1 + 32) >> 6);
        palette[6] = 0;
        palette[7] = 255;
    }
    uint64_t indices = 0; // 16 texels x 3 bits, low texel first (spbcdecode.c:143-144)
    for (unsigned i = 0; i < 6; i++) indices |= (uint64_t)block[2 + i] << (8 * i);
    bool opaque = true, binary = true;
    for (unsigned i = 0; i < 16; i++) {
        unsigned value = palette[(indices >> (3 * i)) & 7];
        if (value != 255) opaque = false;
        if (value != 0 && value != 255) binary = false;
    }
    if (opaque) return SPBCAlphaOpaque;
    return binary ? SPBCAlphaBinary : SPBCAlphaGraded;
}

static void spBCEligibilityAdd(_Atomic uint64_t *counter, uint64_t value) {
    atomic_fetch_add_explicit(counter, value, memory_order_relaxed);
}

static unsigned spBCEligibilityDimensionBucket(size_t width, size_t height, size_t depth) {
    size_t edge = width > height ? width : height;
    if (depth > edge) edge = depth;
    return edge <= 256 ? 0 : edge <= 512 ? 1 : edge <= 1024 ? 2 : edge <= 2048 ? 3 : 4;
}

static unsigned spBCEligibilityMipBucket(size_t levels) {
    return levels <= 1 ? 0 : levels <= 4 ? 1 : levels <= 8 ? 2 : levels <= 12 ? 3 : 4;
}

void SPBCEligibilityInit(SPBCEligibility *stats) {
    if (!stats) return;
    memset(stats, 0, sizeof *stats);
    stats->enabled = false;
    stats->sampleEvery = 1;
}

void SPBCEligibilityEnable(SPBCEligibility *stats, unsigned sampleEvery) {
    if (!stats) return;
    stats->enabled = true;
    stats->sampleEvery = sampleEvery ? sampleEvery : 1;
}

void SPBCEligibilityBegin(SPBCEligibility *stats, SPBCEligibilityTexture *texture,
                          unsigned long format, unsigned long type,
                          size_t width, size_t height, size_t depth,
                          size_t levels, size_t arrayLength, size_t samples) {
    if (!stats || !texture || !stats->enabled) return;
    unsigned index;
    if (format == 132 || format == 133) index = 0;
    else if (format == 134 || format == 135) index = 1;
    else return;
    memset(texture, 0, sizeof *texture);
    texture->began = true;
    texture->format = index;
    texture->allOpaque = true;
    spBCEligibilityAdd(&stats->textures[index], 1);
    if (format == 133 || format == 135) spBCEligibilityAdd(&stats->srgbTextures, 1);
    spBCEligibilityAdd(&stats->dimensionTextures[spBCEligibilityDimensionBucket(width, height, depth)], 1);
    spBCEligibilityAdd(&stats->mipTextures[spBCEligibilityMipBucket(levels)], 1);
    SPBCSize base = {width, height, depth};
    SPBCKind kind = index == 0 ? SPBC2 : SPBC3;
    // The device has no BC sampling: RGBA8 is the memory baseline this
    // diagnostic compares against, and ASTC 4x4 is the demotion target.
    texture->rgbaBytes = SPBCTextureBytes(kind, base, type, levels, arrayLength, samples);
    texture->astcBytes = SPBCASTCTextureBytes(base, type, levels, arrayLength);
}

// Refreshes the two per-texture credits. A later content call invalidates the
// strict credit because a creation-time proof cannot survive it; the
// optimistic counter keeps a texture whose sampled blocks all stayed opaque.
static void spBCEligibilityCredit(SPBCEligibility *stats, SPBCEligibilityTexture *texture) {
    bool provable = texture->sampled && texture->allOpaque && !texture->hasPartial &&
                    texture->rgbaBytes > texture->astcBytes;
    bool strict = provable && texture->contentCalls == 1;
    bool optimistic = provable;
    int64_t strictBytes = strict ? (int64_t)(texture->rgbaBytes - texture->astcBytes) : 0;
    int64_t optimisticBytes = optimistic ? (int64_t)(texture->rgbaBytes - texture->astcBytes) : 0;
    if (strictBytes != texture->creditedBytes) {
        atomic_fetch_add_explicit(&stats->sampledSavedBytes,
                                  strictBytes - texture->creditedBytes, memory_order_relaxed);
        texture->creditedBytes = strictBytes;
        texture->credited = strict;
    }
    if (optimisticBytes != texture->optimisticBytes) {
        atomic_fetch_add_explicit(&stats->sampledOptimisticBytes,
                                  optimisticBytes - texture->optimisticBytes, memory_order_relaxed);
        texture->optimisticBytes = optimisticBytes;
        texture->optimisticCredited = optimistic;
    }
}

void SPBCEligibilityBlocks(SPBCEligibility *stats, SPBCEligibilityTexture *texture,
                           const uint8_t *blocks, size_t blockRowBytes,
                           size_t originX, size_t originY,
                           size_t width, size_t height,
                           size_t level, size_t slice) {
    if (!stats || !texture || !texture->began || !stats->enabled || !blocks || !width || !height)
        return;
    if (originX > SIZE_MAX - width || originY > SIZE_MAX - height) return;

    texture->contentCalls++;
    spBCEligibilityAdd(&stats->contentCalls, 1);
    if (texture->contentCalls > 1) {
        spBCEligibilityAdd(&stats->updates, 1);
        if (texture->contentCalls == 2) spBCEligibilityAdd(&stats->texturesUpdated, 1);
    }

    unsigned every = stats->sampleEvery ? stats->sampleEvery : 1;
    size_t firstX = originX / 4, firstY = originY / 4;
    size_t lastX = (originX + width - 1) / 4, lastY = (originY + height - 1) / 4;
    size_t endX = originX + width, endY = originY + height;
    for (size_t by = firstY; by <= lastY; by++) {
        for (size_t bx = firstX; bx <= lastX; bx++) {
            // A block counts only when the upload covers all four texels on
            // both axes. Elsewhere the untouched texels may still hold alpha
            // from an earlier write, so the block proves nothing.
            if (bx > (SIZE_MAX - 4) / 4 || by > (SIZE_MAX - 4) / 4 ||
                bx * 4 < originX || bx * 4 + 4 > endX ||
                by * 4 < originY || by * 4 + 4 > endY) {
                spBCEligibilityAdd(&stats->blocksPartial, 1);
                texture->hasPartial = true;
                continue;
            }
            spBCEligibilityAdd(&stats->blocksSeen, 1);
            // Deterministic 1-in-N stride over absolute block coordinates,
            // level, and slice: independent of upload order and cheap.
            uint64_t ordinal = (bx & 0xFFF) | ((by & 0xFFF) << 12) |
                               ((level & 0xF) << 24) | ((slice & 0xFF) << 28);
            if (ordinal % every) continue;
            spBCEligibilityAdd(&stats->blocksSampled, 1);
            const uint8_t *block = blocks + (by - firstY) * blockRowBytes +
                                   (bx - firstX) * 16;
            SPBCAlphaClass alpha = texture->format == 0 ? SPBC2BlockAlpha(block)
                                                        : SPBC3BlockAlpha(block);
            texture->sampled = true;
            texture->sampledBlocks++;
            spBCEligibilityAdd(&stats->alpha[texture->format][alpha], 1);
            switch (alpha) {
                case SPBCAlphaOpaque: texture->opaqueBlocks++; break;
                case SPBCAlphaBinary: texture->binaryBlocks++; texture->allOpaque = false; break;
                case SPBCAlphaGraded: texture->gradedBlocks++; texture->allOpaque = false; break;
            }
        }
    }
    spBCEligibilityCredit(stats, texture);
}

size_t SPBCEligibilityLog(const SPBCEligibility *stats, char *buffer, size_t capacity) {
    if (!stats) return 0;
    const _Atomic uint64_t *a2 = stats->alpha[0], *a3 = stats->alpha[1];
    int written = snprintf(buffer, capacity,
        "SP_BC_ELIG enabled=%d sample=%u calls=%" PRIu64 " updates=%" PRIu64
        " updatedTextures=%" PRIu64 " textures=%" PRIu64 " bc2=%" PRIu64 " bc3=%" PRIu64
        " srgb=%" PRIu64 " blocks=%" PRIu64 "/%" PRIu64 " partial=%" PRIu64
        " opaque=%" PRIu64 " binary=%" PRIu64 " graded=%" PRIu64
        " bc2Alpha=%" PRIu64 "/%" PRIu64 "/%" PRIu64
        " bc3Alpha=%" PRIu64 "/%" PRIu64 "/%" PRIu64
        " dims=%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64
        " mips=%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64
        " savedUpperBytes=%" PRId64 " savedOptimisticBytes=%" PRId64,
        stats->enabled ? 1 : 0, stats->sampleEvery,
        atomic_load_explicit(&stats->contentCalls, memory_order_relaxed),
        atomic_load_explicit(&stats->updates, memory_order_relaxed),
        atomic_load_explicit(&stats->texturesUpdated, memory_order_relaxed),
        atomic_load_explicit(&stats->textures[0], memory_order_relaxed) +
            atomic_load_explicit(&stats->textures[1], memory_order_relaxed),
        atomic_load_explicit(&stats->textures[0], memory_order_relaxed),
        atomic_load_explicit(&stats->textures[1], memory_order_relaxed),
        atomic_load_explicit(&stats->srgbTextures, memory_order_relaxed),
        atomic_load_explicit(&stats->blocksSeen, memory_order_relaxed),
        atomic_load_explicit(&stats->blocksSampled, memory_order_relaxed),
        atomic_load_explicit(&stats->blocksPartial, memory_order_relaxed),
        atomic_load_explicit(&a2[SPBCAlphaOpaque], memory_order_relaxed) +
            atomic_load_explicit(&a3[SPBCAlphaOpaque], memory_order_relaxed),
        atomic_load_explicit(&a2[SPBCAlphaBinary], memory_order_relaxed) +
            atomic_load_explicit(&a3[SPBCAlphaBinary], memory_order_relaxed),
        atomic_load_explicit(&a2[SPBCAlphaGraded], memory_order_relaxed) +
            atomic_load_explicit(&a3[SPBCAlphaGraded], memory_order_relaxed),
        atomic_load_explicit(&a2[SPBCAlphaOpaque], memory_order_relaxed),
        atomic_load_explicit(&a2[SPBCAlphaBinary], memory_order_relaxed),
        atomic_load_explicit(&a2[SPBCAlphaGraded], memory_order_relaxed),
        atomic_load_explicit(&a3[SPBCAlphaOpaque], memory_order_relaxed),
        atomic_load_explicit(&a3[SPBCAlphaBinary], memory_order_relaxed),
        atomic_load_explicit(&a3[SPBCAlphaGraded], memory_order_relaxed),
        atomic_load_explicit(&stats->dimensionTextures[0], memory_order_relaxed),
        atomic_load_explicit(&stats->dimensionTextures[1], memory_order_relaxed),
        atomic_load_explicit(&stats->dimensionTextures[2], memory_order_relaxed),
        atomic_load_explicit(&stats->dimensionTextures[3], memory_order_relaxed),
        atomic_load_explicit(&stats->dimensionTextures[4], memory_order_relaxed),
        atomic_load_explicit(&stats->mipTextures[0], memory_order_relaxed),
        atomic_load_explicit(&stats->mipTextures[1], memory_order_relaxed),
        atomic_load_explicit(&stats->mipTextures[2], memory_order_relaxed),
        atomic_load_explicit(&stats->mipTextures[3], memory_order_relaxed),
        atomic_load_explicit(&stats->mipTextures[4], memory_order_relaxed),
        atomic_load_explicit(&stats->sampledSavedBytes, memory_order_relaxed),
        atomic_load_explicit(&stats->sampledOptimisticBytes, memory_order_relaxed));
    return written < 0 ? 0 : (size_t)written;
}
