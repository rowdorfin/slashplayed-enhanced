// Host regression for sampling limits; this is not a runtime integration test.
#include "spbceligibility.h"
#include <assert.h>
#include <string.h>

int main(void) {
    SPBCEligibility s;
    SPBCEligibilityTexture t;
    unsigned char blocks[64];
    memset(blocks, 255, sizeof blocks);
    // One unsampled graded block must not be interpreted as proven opaque.
    memset(blocks + 16, 0x11, 8);
    SPBCEligibilityInit(&s);
    SPBCEligibilityEnable(&s, 2);
    SPBCEligibilityBegin(&s, &t, 132, 2, 8, 8, 1, 1, 1, 1);
    SPBCEligibilityBlocks(&s, &t, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(s.blocksSeen == 4 && s.blocksSampled == 2 && t.allOpaque && t.credited);
    // The same input without sampling detects the hidden graded block.
    SPBCEligibilityInit(&s);
    SPBCEligibilityEnable(&s, 1);
    SPBCEligibilityBegin(&s, &t, 132, 2, 8, 8, 1, 1, 1, 1);
    SPBCEligibilityBlocks(&s, &t, blocks, 32, 0, 0, 8, 8, 0, 0);
    assert(t.gradedBlocks == 1 && !t.credited);
    // A short mip edge cannot prove an entire compressed block.
    memset(blocks, 255, sizeof blocks);
    SPBCEligibilityInit(&s);
    SPBCEligibilityEnable(&s, 1);
    SPBCEligibilityBegin(&s, &t, 134, 2, 4, 4, 1, 2, 1, 1);
    SPBCEligibilityBlocks(&s, &t, blocks, 16, 0, 0, 2, 2, 1, 0);
    assert(s.blocksPartial == 1 && s.blocksSampled == 0 && !t.credited);
    return 0;
}
