// Synthetic model of the Darwin wrapper's coverage decisions.
//
// The real wrapper (spallocdarwin.inc) needs mach/malloc APIs, so this file
// exercises the same core calls with the same decisions and keeps a "truth"
// ledger next to the tracker. Each scenario prints the signed deviation
// (tracked.live - truth.live); the assertions pin the mechanism, not a fix.
//
// Page mask 0x3fff models the 16 KiB page of Apple silicon; the host running
// this test may use 4 KiB pages, so the mask is explicit.
#define _GNU_SOURCE
#include "../spalloctrack.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#define MIB (1024u * 1024u)
#define PAGE_MASK 0x3fffu

static struct sp_alloc_tracker tracker;
static uintptr_t pc[SP_ALLOC_FRAMES] = {1, 2, 3};

static void reset(void) {
    memset(&tracker, 0, sizeof tracker);
}

static void add(uintptr_t address, size_t size, size_t usable) {
    sp_alloc_add(&tracker, address, size, usable, SP_HEAP, pc, 1, 0, 0, false);
}

static void remove_block(uintptr_t address) {
    sp_alloc_remove(&tracker, sp_alloc_find(&tracker, address), 1, false);
}

// The wrapper skips free() for pointers that are not page-aligned. The same
// decision is modelled here for a 16 KiB page.
static bool wrapper_frees(uintptr_t address) {
    return !(address & PAGE_MASK);
}

static void report(const char *name, int64_t tracked, int64_t truth) {
    printf("%-24s tracked=%" PRId64 " truth=%" PRId64 " deviation=%+" PRId64 "\n",
           name, tracked, truth, tracked - truth);
}

static void skipped_free(void) {
    reset();
    const uintptr_t aligned = 0x100000000u;
    const uintptr_t misaligned[3] = {0x100001010u, 0x100002020u, 0x100003030u};
    const size_t size = 4 * MIB;
    add(aligned, size, size);
    for (unsigned i = 0; i < 3; i++) add(misaligned[i], size, size);
    assert(tracker.live == 4 * size);

    remove_block(aligned);
    assert(!wrapper_frees(misaligned[0]) && !wrapper_frees(misaligned[1]) && !wrapper_frees(misaligned[2]));
    // A skipped free leaves the record; the truth ledger already dropped all four.
    report("a) skipped free", (int64_t)tracker.live, 0);
    assert(tracker.live == 3 * size);

    // The dump's only cleanup is malloc_size(address). A freed address can
    // still report its old usable size, in which case nothing is removed.
    for (unsigned i = 0; i < 3; i++) assert(misaligned[i] & PAGE_MASK);
    report("a) after dump UB", (int64_t)tracker.live, 0);
    for (unsigned i = 0; i < 3; i++) remove_block(misaligned[i]);
    assert(tracker.live == 0);
}

static void requested_vs_usable(void) {
    reset();
    const size_t requested = MIB, usable = MIB + 64 * 1024u;
    for (unsigned i = 0; i < 8; i++) add(0x200000000u + i * 0x100000u, requested, usable);
    int64_t truth = (int64_t)(8 * usable);
    report("b) requested/usable", (int64_t)tracker.live, truth);
    assert((int64_t)tracker.live - truth == -(int64_t)(8 * 64 * 1024u));
}

static void pointer_reuse(void) {
    reset();
    const uintptr_t address = 0x300001010u;  // deliberately not page-aligned
    add(address, 2 * MIB, 2 * MIB);
    // Free is skipped; then a below-threshold malloc reuses the same address.
    // The wrapper does not call sp_alloc_add for the small allocation.
    report("c) reuse, small", (int64_t)tracker.live, 0);
    assert(tracker.live == 2 * MIB);

    // A tracked allocation at the same address makes sp_alloc_add remove the
    // stale record first, so the reuse is counted once.
    add(address, MIB, MIB);
    report("c) reuse, tracked", (int64_t)tracker.live, MIB);
    assert(tracker.live == MIB);
}

static void missed_interception(void) {
    reset();
    uintptr_t untracked = 0x400000000u;
    // A malloc/free pair that the wrapper never records leaves no state.
    assert(tracker.live == 0);
    report("d) untracked free", (int64_t)tracker.live, 0);

    // realloc(untracked, 2 MiB): old.kind is 0, but the new block is tracked.
    add(untracked + 0x1000, 2 * MIB, 2 * MIB);
    report("d) realloc untracked", (int64_t)tracker.live, 2 * MIB);
    assert(tracker.live == 2 * MIB);

    // realloc(tracked, 128 KiB): the old record is removed, the new one is
    // below the 256 KiB floor and is not added.
    struct sp_alloc_block old = sp_alloc_realloc_begin(&tracker, untracked + 0x1000);
    sp_alloc_realloc_end(&tracker, old, true, 2);
    report("d) shrink below floor", (int64_t)tracker.live, 0);
    assert(tracker.live == 0);

    // realloc failure keeps the old block and adds nothing.
    add(0x400002000u, MIB, MIB);
    old = sp_alloc_realloc_begin(&tracker, 0x400002000u);
    sp_alloc_realloc_end(&tracker, old, false, 3);
    report("d) realloc failure", (int64_t)tracker.live, MIB);
    assert(tracker.live == MIB);
}

int main(void) {
    skipped_free();
    requested_vs_usable();
    pointer_reuse();
    missed_interception();
    puts("allocation coverage model passed");
    return 0;
}
