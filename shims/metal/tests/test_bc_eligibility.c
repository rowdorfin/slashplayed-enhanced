#include "spbceligibility.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static unsigned alphaOf(const uint8_t block[16], unsigned texel) {
    // Independent BC3 alpha decode for the test (sevenths/fifths per spec).
    static const unsigned sevenths[6] = {9, 18, 27, 37, 46, 55};
    static const unsigned fifths[4] = {13, 26, 38, 51};
    unsigned a0 = block[0], a1 = block[1], palette[8] = {a0, a1};
    if (a0 > a1)
        for (unsigned i = 0; i < 6; i++)
            palette[i + 2] = ((64 - sevenths[i]) * a0 + sevenths[i] * a1 + 32) >> 6;
    else {
        for (unsigned i = 0; i < 4; i++)
            palette[i + 2] = ((64 - fifths[i]) * a0 + fifths[i] * a1 + 32) >> 6;
        palette[6] = 0;
        palette[7] = 255;
    }
    unsigned index = texel * 3;
    unsigned value = 0;
    for (unsigned bit = 0; bit < 3; bit++)
        value |= (block[2 + (index + bit) / 8] >> ((index + bit) % 8) & 1) << bit;
    return palette[value];
}

static void setBC3Indices(uint8_t block[16], unsigned index) {
    uint64_t bits = 0;
    for (unsigned texel = 0; texel < 16; texel++) bits |= (uint64_t)index << (3 * texel);
    for (unsigned i = 0; i < 6; i++) block[2 + i] = (uint8_t)(bits >> (8 * i));
}

static void setBC3Alternating(uint8_t block[16], unsigned even, unsigned odd) {
    uint64_t bits = 0;
    for (unsigned texel = 0; texel < 16; texel++)
        bits |= (uint64_t)(texel & 1 ? odd : even) << (3 * texel);
    for (unsigned i = 0; i < 6; i++) block[2 + i] = (uint8_t)(bits >> (8 * i));
}

static void testBlockAlpha(void) {
    uint8_t block[16];
    memset(block, 0xff, sizeof block);
    assert(SPBC2BlockAlpha(block) == SPBCAlphaOpaque);
    assert(SPBC3BlockAlpha(block) == SPBCAlphaOpaque); // a0 = a1 = 255

    memset(block, 0x0f, 8); // every byte holds alpha 0 and 15
    assert(SPBC2BlockAlpha(block) == SPBCAlphaBinary);
    block[0] = 0xf0; // still 0 and 15
    block[1] = 0x00;
    assert(SPBC2BlockAlpha(block) == SPBCAlphaBinary);
    block[2] = 0x01; // nibble 1 is graded
    assert(SPBC2BlockAlpha(block) == SPBCAlphaGraded);

    // BC3: endpoints 255/0 select 255 and 0 directly.
    memset(block, 0, sizeof block);
    block[0] = 255;
    block[1] = 0;
    setBC3Alternating(block, 0, 1);
    assert(SPBC3BlockAlpha(block) == SPBCAlphaBinary);

    // a0 <= a1 mode: index 6 is 0 and index 7 is 255.
    block[0] = 0;
    block[1] = 255;
    setBC3Alternating(block, 6, 7);
    assert(SPBC3BlockAlpha(block) == SPBCAlphaBinary);

    // Index 2 in the a0 <= a1 mode lands on a fifth: graded.
    setBC3Indices(block, 2);
    assert(SPBC3BlockAlpha(block) == SPBCAlphaGraded);
    assert(alphaOf(block, 0) > 0 && alphaOf(block, 0) < 255);

    // Index 1 is the a1 endpoint (255), still opaque together with index 7.
    setBC3Alternating(block, 1, 7);
    assert(SPBC3BlockAlpha(block) == SPBCAlphaOpaque);
}

static void makeBlocks(uint8_t *blocks, size_t count, unsigned alphaClass) {
    for (size_t i = 0; i < count; i++) {
        uint8_t *block = blocks + i * 16;
        memset(block, 0xff, 16);
        if (alphaClass == SPBCAlphaBinary) memset(block, 0x0f, 8);
        if (alphaClass == SPBCAlphaGraded) memset(block, 0x11, 8);
    }
}

static void testOpaqueCredit(void) {
    SPBCEligibility stats;
    SPBCEligibilityInit(&stats);
    assert(!stats.enabled);
    SPBCEligibilityEnable(&stats, 1);
    SPBCEligibilityTexture texture;
    memset(&texture, 0xff, sizeof texture); // Begin must fully initialize it
    SPBCEligibilityBegin(&stats, &texture, 132, 2, 8, 8, 1, 1, 1, 1);
    assert(texture.began);
    assert(texture.rgbaBytes == 256);
    assert(texture.astcBytes == 64);

    uint8_t blocks[64];
    makeBlocks(blocks, 4, SPBCAlphaOpaque);
    SPBCEligibilityBlocks(&stats, &texture, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(texture.contentCalls == 1);
    assert(stats.blocksSeen == 4);
    assert(stats.blocksSampled == 4);
    assert(stats.alpha[0][SPBCAlphaOpaque] == 4);
    assert(texture.credited);
    assert(stats.sampledSavedBytes == 192);
    assert(stats.sampledOptimisticBytes == 192);

    char line[512];
    size_t length = SPBCEligibilityLog(&stats, line, sizeof line);
    assert(length == strlen(line));
    assert(strstr(line, "SP_BC_ELIG enabled=1 sample=1") == line);
    assert(strstr(line, "textures=1 bc2=1 bc3=0 srgb=0") != NULL);
    assert(strstr(line, "blocks=4/4 partial=0") != NULL);
    assert(strstr(line, "opaque=4 binary=0 graded=0") != NULL);
    assert(strstr(line, "savedUpperBytes=192 savedOptimisticBytes=192") != NULL);
    assert(strstr(line, "dims=1,0,0,0,0") != NULL);
    assert(strstr(line, "mips=1,0,0,0,0") != NULL);
    SPBCEligibilityLog(&stats, line, 8); // must still NUL terminate
    assert(strlen(line) == 7);
}

static void testMixedAndUpdates(void) {
    SPBCEligibility stats;
    SPBCEligibilityInit(&stats);
    SPBCEligibilityEnable(&stats, 1);
    SPBCEligibilityTexture texture;
    SPBCEligibilityBegin(&stats, &texture, 134, 2, 8, 8, 1, 1, 1, 1);
    uint8_t blocks[64];
    makeBlocks(blocks, 4, SPBCAlphaOpaque);
    memset(blocks + 2 * 16, 0x11, 8); // one graded block
    memset(blocks + 3 * 16, 0x00, 8); // one binary block
    SPBCEligibilityBlocks(&stats, &texture, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(texture.opaqueBlocks == 2 && texture.binaryBlocks == 1 && texture.gradedBlocks == 1);
    assert(!texture.allOpaque);
    assert(!texture.credited);
    assert(stats.sampledSavedBytes == 0);
    assert(stats.alpha[1][SPBCAlphaOpaque] == 2);

    // A later opaque call cannot restore a creation-time proof.
    SPBCEligibilityTexture clean;
    SPBCEligibilityBegin(&stats, &clean, 132, 2, 8, 8, 1, 1, 1, 1);
    makeBlocks(blocks, 4, SPBCAlphaOpaque);
    SPBCEligibilityBlocks(&stats, &clean, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(stats.sampledSavedBytes == 192);
    SPBCEligibilityBlocks(&stats, &clean, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(clean.contentCalls == 2);
    assert(stats.updates == 1);
    assert(stats.texturesUpdated == 1);
    assert(!clean.credited);
    assert(stats.sampledSavedBytes == 0); // strict credit removed
    assert(stats.sampledOptimisticBytes == 192); // the clean texture remains opaque
}

static void testUnalignedAndSampling(void) {
    SPBCEligibility stats;
    SPBCEligibilityInit(&stats);
    SPBCEligibilityEnable(&stats, 1);
    SPBCEligibilityTexture texture;
    SPBCEligibilityBegin(&stats, &texture, 132, 2, 8, 8, 1, 1, 1, 1);
    uint8_t blocks[64];
    makeBlocks(blocks, 4, SPBCAlphaOpaque);
    // A 4x4 region at (2,2): all four blocks it touches are partially covered.
    SPBCEligibilityBlocks(&stats, &texture, blocks, 32, 2, 2, 4, 4, 0, 0);
    assert(stats.blocksSeen == 0);
    assert(stats.blocksPartial == 4);
    assert(texture.hasPartial && !texture.credited);
    assert(stats.sampledSavedBytes == 0);

    // A single fully covered block at (4,4) is sampled; credit is the whole
    // texture, which is why the log carries sample= and the README calls it an
    // upper bound.
    SPBCEligibilityTexture one;
    SPBCEligibilityBegin(&stats, &one, 132, 2, 8, 8, 1, 1, 1, 1);
    SPBCEligibilityBlocks(&stats, &one, blocks, 32, 4, 4, 4, 4, 0, 0);
    assert(stats.blocksSeen == 1 && stats.blocksSampled == 1);
    assert(one.credited);

    // 1 in 2 over a 2x2 block texture samples (0,0) and (0,1).
    SPBCEligibility sampled;
    SPBCEligibilityInit(&sampled);
    SPBCEligibilityEnable(&sampled, 2);
    SPBCEligibilityTexture everyOther;
    SPBCEligibilityBegin(&sampled, &everyOther, 132, 2, 8, 8, 1, 1, 1, 1);
    SPBCEligibilityBlocks(&sampled, &everyOther, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(sampled.blocksSeen == 4);
    assert(sampled.blocksSampled == 2);
    assert(everyOther.opaqueBlocks == 2);

    char line[512];
    SPBCEligibilityLog(&sampled, line, sizeof line);
    assert(strstr(line, "sample=2") != NULL);
    assert(strstr(line, "blocks=4/2") != NULL);
}

static void testRowStrideAndBuckets(void) {
    SPBCEligibility stats;
    SPBCEligibilityInit(&stats);
    SPBCEligibilityEnable(&stats, 1);
    SPBCEligibilityTexture texture;
    SPBCEligibilityBegin(&stats, &texture, 135, 2, 4, 8, 1, 2, 1, 1);
    uint64_t bc2Textures = stats.textures[0], bc3Textures = stats.textures[1];
    assert(stats.srgbTextures == 1);
    assert(stats.dimensionTextures[0] == 1);
    assert(stats.mipTextures[1] == 1); // two levels
    // 1x2 blocks with a padded source row: the second block starts at byte 32.
    uint8_t blocks[48];
    memset(blocks, 0xff, sizeof blocks);
    memset(blocks + 32, 0x11, 8);
    SPBCEligibilityBlocks(&stats, &texture, blocks, 32, 0, 0, 4, 8, 0, 0);
    assert(stats.blocksSeen == 2);
    assert(texture.opaqueBlocks == 1 && texture.gradedBlocks == 1);
    assert(!texture.credited);

    SPBCEligibilityTexture large;
    SPBCEligibilityBegin(&stats, &large, 134, 3, 2048, 512, 1, 7, 1, 1);
    assert(stats.dimensionTextures[3] == 1);
    assert(stats.mipTextures[2] == 1);
    assert(stats.textures[1] == bc3Textures + 1);

    // An unsupported format registers nothing.
    SPBCEligibilityTexture ignored;
    memset(&ignored, 0, sizeof ignored);
    SPBCEligibilityBegin(&stats, &ignored, 130, 2, 4, 4, 1, 1, 1, 1);
    assert(!ignored.began);
    assert(stats.textures[0] == bc2Textures && stats.textures[1] == bc3Textures + 1);
}

static void testDisabled(void) {
    SPBCEligibility stats;
    SPBCEligibilityInit(&stats);
    assert(!stats.enabled);
    SPBCEligibilityTexture texture;
    memset(&texture, 0, sizeof texture);
    uint8_t blocks[64];
    makeBlocks(blocks, 4, SPBCAlphaOpaque);
    // Begin and Blocks are inert while disabled, and no counter moves.
    SPBCEligibilityBegin(&stats, &texture, 132, 2, 8, 8, 1, 1, 1, 1);
    assert(!texture.began);
    SPBCEligibilityBlocks(&stats, &texture, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(stats.contentCalls == 0 && stats.blocksSeen == 0 && stats.blocksSampled == 0);
    assert(stats.sampledSavedBytes == 0 && stats.sampledOptimisticBytes == 0);
    char line[512];
    SPBCEligibilityLog(&stats, line, sizeof line);
    assert(strstr(line, "enabled=0") != NULL);
    assert(strstr(line, "calls=0") != NULL);
}

int main(void) {
    testBlockAlpha();
    testOpaqueCredit();
    testMixedAndUpdates();
    testUnalignedAndSampling();
    testRowStrideAndBuckets();
    testDisabled();
    printf("SP_BC_ELIG tests passed\n");
    return 0;
}
