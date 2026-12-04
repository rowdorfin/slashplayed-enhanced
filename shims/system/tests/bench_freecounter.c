// Cost of the misaligned-free counter when tracking is on.
//
// The wrapper's free() counts every misaligned pointer it skips. This measures
// the old design (one shared atomic), a plain thread-local counter, a
// TLS-indexed padded slot, a pthread_getspecific slot per call, and the real
// sp_alloc_skip_free, at 1, 4, and 8 threads over 10 million frees per
// configuration. Host numbers only: the Darwin wrapper and its threads are not
// measured here.
//
// Build with the other tracker tests: cc -O2 -pthread bench_freecounter.c
// ../spalloctrack.c
#include "../spalloctrack.h"
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>

enum { TotalFrees = 10000000, MaxThreads = 8, Repeats = 3, Slots = 64 };

typedef struct {
    _Atomic uint64_t count;
    char pad[64 - sizeof(uint64_t)];
} Slot;

static struct sp_alloc_tracker tracker;
static atomic_uint ready, go, next_slot;
static _Atomic uint64_t shared_counter;
static unsigned threads;
static int mode;  // 1 shared, 2 tls, 3 tls slot, 4 getspecific slot, 5 real
static _Thread_local uint64_t tls_count;
static _Thread_local unsigned tls_slot;
static Slot slots[Slots];
static pthread_key_t slot_key;
static volatile uintptr_t sinks[MaxThreads];

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}

static Slot *getspecific_slot(void) {
    Slot *slot = pthread_getspecific(slot_key);
    if (!slot) {
        slot = &slots[atomic_fetch_add(&next_slot, 1) % Slots];
        pthread_setspecific(slot_key, slot);
    }
    return slot;
}

static void *worker(void *arg) {
    uintptr_t id = (uintptr_t)arg;
    uint64_t count = TotalFrees / threads + (id < TotalFrees % threads);
    uintptr_t sink = 0;
    if (mode == 3 && !tls_slot) tls_slot = atomic_fetch_add(&next_slot, 1) % Slots + 1;
    atomic_fetch_add(&ready, 1);
    while (!atomic_load(&go)) {}
    for (uint64_t i = 0; i < count; i++) {
        sink += i;
        if (mode == 1) atomic_fetch_add_explicit(&shared_counter, 1, memory_order_relaxed);
        else if (mode == 2) tls_count++;
        else if (mode == 3) atomic_fetch_add_explicit(&slots[tls_slot - 1].count, 1, memory_order_relaxed);
        else if (mode == 4) atomic_fetch_add_explicit(&getspecific_slot()->count, 1, memory_order_relaxed);
        else if (mode == 5) sp_alloc_skip_free(&tracker);
    }
    sinks[id] = sink;
    return NULL;
}

static double run(unsigned count, int which) {
    pthread_t ids[MaxThreads];
    threads = count;
    mode = which;
    atomic_store(&ready, 0);
    atomic_store(&go, 0);
    for (uintptr_t i = 0; i < count; i++) pthread_create(&ids[i], NULL, worker, (void *)i);
    while (atomic_load(&ready) < count) {}
    uint64_t start = now_ns();
    atomic_store(&go, 1);
    for (unsigned i = 0; i < count; i++) pthread_join(ids[i], NULL);
    return (double)(now_ns() - start) / (double)TotalFrees;
}

static void minimum(double *target, double value) {
    if (value < *target) *target = value;
}

int main(void) {
    static const unsigned counts[] = {1, 4, 8};
    pthread_key_create(&slot_key, NULL);
    printf("%-7s %8s %9s %8s %9s %9s %8s\n", "threads", "base", "shared", "tls", "tlsSlot",
           "getSpec", "real");
    for (unsigned c = 0; c < sizeof counts / sizeof counts[0]; c++) {
        unsigned count = counts[c];
        double base = 1e9, shared = 1e9, tls = 1e9, slot = 1e9, spec = 1e9, real = 1e9;
        for (int repeat = 0; repeat < Repeats; repeat++) {
            minimum(&base, run(count, 0));
            minimum(&shared, run(count, 1));
            minimum(&tls, run(count, 2));
            minimum(&slot, run(count, 3));
            minimum(&spec, run(count, 4));
            minimum(&real, run(count, 5));
        }
        printf("%-7u %8.2f %9.2f %8.2f %9.2f %9.2f %8.2f\n", count, base, shared, tls, slot,
               spec, real);
    }
    return 0;
}
