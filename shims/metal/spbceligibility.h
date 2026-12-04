// derived from Tolkara (MIT), Copyright (c) 2026 Vasilii Kharitonov and the Tolkara contributors
// SPDX-License-Identifier: MIT

// Alpha eligibility diagnostics for BC2/BC3 uploads. Plain C with no Metal
// dependency, so the runtime shim and host tests use the same code.
//
// This module never changes a texture format. Marco 2.1 showed that no safe
// creation-time signal exists (research/eligibility/README.md): the physical
// format is fixed before any content arrives. The API therefore only counts
// what the upload stream proves and estimates an upper bound for the memory a
// BC1/ASTC demotion would save. It stores counters, never texel content, and
// keeps no per-block state.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum {
    SPBCEligibilityFormats = 2,          // BC2, BC3
    SPBCEligibilityAlphaClasses = 3,     // opaque, binary, graded
    SPBCEligibilityDimensionBuckets = 5, // <=256, <=512, <=1024, <=2048, larger
    SPBCEligibilityMipBuckets = 5,       // 1, <=4, <=8, <=12, more
};

// Alpha content of one 4x4 block. Opaque means every texel is 255; binary
// means every texel is 0 or 255 (and at least one is 0); graded is anything
// else. Binary alpha is counted but never eligible: the BC1 demotion loses it.
typedef enum {
    SPBCAlphaOpaque = 0,
    SPBCAlphaBinary = 1,
    SPBCAlphaGraded = 2,
} SPBCAlphaClass;

SPBCAlphaClass SPBC2BlockAlpha(const uint8_t block[16]);
SPBCAlphaClass SPBC3BlockAlpha(const uint8_t block[16]);

// Global counters. Every field is atomic so the shim can feed them from the
// client's upload threads; a texture record itself is not thread safe and the
// caller must serialize the calls that share one.
typedef struct {
    bool enabled;          // false by default; set before the first upload
    unsigned sampleEvery;  // 1 inspects every block; N inspects 1 in N
    _Atomic uint64_t contentCalls;   // Blocks() calls with at least one block
    _Atomic uint64_t updates;        // calls after the first one for a texture
    _Atomic uint64_t texturesUpdated; // textures that received more than one call
    _Atomic uint64_t blocksSeen;     // fully covered blocks in the calls
    _Atomic uint64_t blocksSampled;  // blocks actually classified
    _Atomic uint64_t blocksPartial;  // blocks not fully covered by the region
    _Atomic uint64_t alpha[SPBCEligibilityFormats][SPBCEligibilityAlphaClasses];
    _Atomic uint64_t textures[SPBCEligibilityFormats];
    _Atomic uint64_t srgbTextures;
    _Atomic uint64_t dimensionTextures[SPBCEligibilityDimensionBuckets];
    _Atomic uint64_t mipTextures[SPBCEligibilityMipBuckets];
    // Strict bound: only single-call textures whose sampled blocks are all
    // opaque. A later update invalidates a creation-time proof, so it removes
    // the credit. The optimistic counter keeps those textures while still
    // opaque. Both are RGBA8 bytes minus ASTC 4x4 bytes.
    _Atomic int64_t sampledSavedBytes;
    _Atomic int64_t sampledOptimisticBytes;
} SPBCEligibility;

// Per-root-texture record. The future hook can embed this in its texture info;
// zeroing it at creation is enough. Fields below are owned by the caller.
typedef struct {
    uint64_t contentCalls;
    uint64_t sampledBlocks, opaqueBlocks, binaryBlocks, gradedBlocks;
    bool began, sampled, allOpaque, hasPartial, credited, optimisticCredited;
    unsigned format;              // 0 = BC2, 1 = BC3
    int64_t creditedBytes, optimisticBytes;
    size_t rgbaBytes, astcBytes;
} SPBCEligibilityTexture;

// Disabled and sampleEvery = 1 by default. Call once before any upload.
void SPBCEligibilityInit(SPBCEligibility *stats);
// Enables and sets sampling. sampleEvery 0 is treated as 1.
void SPBCEligibilityEnable(SPBCEligibility *stats, unsigned sampleEvery);

// Registers one root texture at creation. format is the MTLPixelFormat number
// (132..135); other formats are ignored. bytes are computed once here for the
// estimate. levels, arrayLength and samples come from the descriptor.
void SPBCEligibilityBegin(SPBCEligibility *stats, SPBCEligibilityTexture *texture,
                          unsigned long format, unsigned long type,
                          size_t width, size_t height, size_t depth,
                          size_t levels, size_t arrayLength, size_t samples);

// Feeds one upload region. blocks points at the first block of the region and
// blockRowBytes is the source stride between block rows. originX/originY are
// texel coordinates inside the level. Partially covered edge blocks are
// counted but never classified: their untouched texels come from earlier
// content, so they cannot prove the block. Sampling is a deterministic stride
// over absolute block coordinates plus level and slice.
void SPBCEligibilityBlocks(SPBCEligibility *stats, SPBCEligibilityTexture *texture,
                           const uint8_t *blocks, size_t blockRowBytes,
                           size_t originX, size_t originY,
                           size_t width, size_t height,
                           size_t level, size_t slice);

// Writes one SP_BC_ELIG line (always NUL terminated when capacity > 0) and
// returns the length the line needs, as snprintf does.
size_t SPBCEligibilityLog(const SPBCEligibility *stats, char *buffer, size_t capacity);
