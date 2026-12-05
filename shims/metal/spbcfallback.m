// derived from Tolkara (MIT), Copyright (c) 2026 Vasilii Kharitonov and the Tolkara contributors
// SPDX-License-Identifier: MIT

#import <Metal/Metal.h>
#import <objc/message.h>
#import <objc/runtime.h>
#import <mach-o/dyld.h>
#import <mach-o/loader.h>
#include <stdatomic.h>
#include <pthread.h>
#import <dispatch/dispatch.h>
#import <mach/mach.h>
#import <mach/mach_time.h>
#import <os/proc.h>
#include <sys/sysctl.h>
#include <stddef.h>
#include <malloc/malloc.h>
#include <stdlib.h>
#import <ptrauth.h>
#import "spbclayout.h"
#import "spbcastc.h"
#import "spbcstaging.h"
#import "spbceligibility.h"
#import "spmetalmeter.h"
#import "spmemorymeter.h"
#import <os/lock.h>

#define RETAINED __attribute__((ns_returns_retained))

// The host layout tests use the public enum values without importing Metal.
_Static_assert(MTLTextureType2D == 2 && MTLTextureType2DArray == 3 && MTLTextureTypeCube == 5 &&
               MTLTextureTypeCubeArray == 6 && MTLTextureType3D == 7, "Metal texture types changed");
_Static_assert(MTLTextureUsageShaderRead == 1 && MTLTextureUsagePixelFormatView == 16 &&
               MTLStorageModeShared == 0 && MTLStorageModePrivate == 2 && MTLStorageModeMemoryless == 3,
               "Metal usage or storage values changed");
_Static_assert(MTLPixelFormatASTC_4x4_sRGB < MTLPixelFormatASTC_4x4_LDR, "Metal ASTC format order changed");
#define SPBC_CHECK_FORMAT(name) _Static_assert((unsigned long)MTLPixelFormat##name == (unsigned long)SPPixelFormat##name, "Metal format changed")
SPBC_CHECK_FORMAT(BC1_RGBA);
SPBC_CHECK_FORMAT(BC1_RGBA_sRGB);
SPBC_CHECK_FORMAT(BC2_RGBA);
SPBC_CHECK_FORMAT(BC2_RGBA_sRGB);
SPBC_CHECK_FORMAT(BC3_RGBA);
SPBC_CHECK_FORMAT(BC3_RGBA_sRGB);
SPBC_CHECK_FORMAT(BC4_RUnorm);
SPBC_CHECK_FORMAT(BC4_RSnorm);
SPBC_CHECK_FORMAT(BC5_RGUnorm);
SPBC_CHECK_FORMAT(BC5_RGSnorm);
SPBC_CHECK_FORMAT(BC6H_RGBFloat);
SPBC_CHECK_FORMAT(BC6H_RGBUfloat);
SPBC_CHECK_FORMAT(BC7_RGBAUnorm);
SPBC_CHECK_FORMAT(BC7_RGBAUnorm_sRGB);
SPBC_CHECK_FORMAT(R8Unorm);
SPBC_CHECK_FORMAT(R8Snorm);
SPBC_CHECK_FORMAT(RG8Unorm);
SPBC_CHECK_FORMAT(RG8Snorm);
SPBC_CHECK_FORMAT(RGBA8Unorm);
SPBC_CHECK_FORMAT(RGBA8Unorm_sRGB);
SPBC_CHECK_FORMAT(RGBA16Float);
#undef SPBC_CHECK_FORMAT

typedef enum {
    SPBCSurface, SPBCBufferTexture, SPBCReplace, SPBCReplaceSlice, SPBCPrivateReplace,
    SPBCPrivateReplaceSlice, SPBCRead,
    SPBCReadSlice, SPBCView, SPBCViewRange, SPBCViewSwizzle, SPBCViewDescriptor,
    SPBCBufferCopy, SPBCBufferCopyOptions, SPBCPrivateSource, SPBCPrivateSourceOptions,
    SPBCReadBlit, SPBCReadBlitOptions, SPBCTextureCopy, SPBCTextureRegion,
    SPBCTextureLevels, SPBCMipgen, SPBCUnsupportedCount
} SPBCUnsupported;

static _Atomic unsigned long long spBCUnsupported[SPBCUnsupportedCount];
static atomic_ullong spBCMipgenCount, spBCCompactRejects[SPBCUnsupportedCount];
static atomic_ullong spBCCompactOpaque, spBCCompactPunch, spBCCompactTicks;
static char spBCCompactDeviceKey;
static bool spBCCompactActive(id device) {
    return objc_getAssociatedObject(device, &spBCCompactDeviceKey) != nil;
}

static const char *const spBCCompactOperations[SPBCUnsupportedCount] = {
    [SPBCReplace] = "replace", [SPBCReplaceSlice] = "replaceSlice",
    [SPBCPrivateReplace] = "privateReplace", [SPBCPrivateReplaceSlice] = "privateReplaceSlice",
    [SPBCRead] = "getBytes", [SPBCReadSlice] = "getBytesSlice",
    [SPBCView] = "view", [SPBCViewRange] = "viewRange", [SPBCViewSwizzle] = "viewSwizzle",
    [SPBCViewDescriptor] = "viewDescriptor",
    [SPBCBufferCopy] = "bufferCopy", [SPBCBufferCopyOptions] = "bufferCopyOptions",
    [SPBCPrivateSource] = "privateSource", [SPBCPrivateSourceOptions] = "privateSourceOptions",
    [SPBCReadBlit] = "readBlit", [SPBCReadBlitOptions] = "readBlitOptions",
    [SPBCTextureCopy] = "copy", [SPBCTextureRegion] = "copyRegion",
    [SPBCTextureLevels] = "copyLevels", [SPBCMipgen] = "mipgen",
};
static _Atomic unsigned long long spBCFormats[24], spBCCompressed, spBCDecoded;
static os_unfair_lock spBCDecodeLock = OS_UNFAIR_LOCK_INIT;
typedef struct { unsigned long long count, total, max; } SPBCDecodeStats;
static SPBCDecodeStats spBCDecodeLifetime, spBCDecodeWindow;
static _Atomic unsigned long long spBCStagingLive, spBCStagingPeak;
static _Atomic unsigned long long spBCStagingAllocatedLive, spBCStagingAllocatedPeak;
static _Atomic unsigned long long spBCMetalAllocationFailures, spBCCPUAllocationFailures, spBCLayoutFailures, spBCDropped;
static _Atomic unsigned long long spBCTextureFailures;
static _Atomic unsigned long long spBCUploadBatchCount, spBCUploadBatchMax, spBCUploadBatchAgeMax;
static atomic_ullong spBCSmallStagingAllocations, spBCStagingPadding;
static SPMemoryHistogram spBCTextureHistogram, spBCRenderTargetHistogram;
static NSHashTable<id<MTLHeap>> *spBCHeaps;
static _Atomic unsigned long long spBCSizingQueries;

enum { SPBCScratchCacheSize = 64 * 1024, SPBCScratchCacheThreads = 4 };
static atomic_uint spBCScratchCaches;
static atomic_ullong spBCScratchCacheHits;

static SPBCStaging spBCStaging;
// Diagnostic only: disabled unless SP_BC_ELIG=1; never changes a texture format.
static SPBCEligibility spBCEligibility;
static NSCondition *spBCStagingCondition(void) {
    static NSCondition *condition;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ condition = [NSCondition new]; });
    return condition;
}

static void spBCMax(_Atomic unsigned long long *maximum, unsigned long long value) {
    unsigned long long previous = atomic_load(maximum);
    while (previous < value && !atomic_compare_exchange_weak(maximum, &previous, value)) {}
}

// The existing texture metadata doubles as a lifetime sentinel. It owns no
// Metal objects. Views count as objects, with their backing charged to the root.
static _Atomic uint64_t spBCLargestRT;

__attribute__((visibility("default"))) uint64_t sp_largest_render_target(void) {
    return atomic_load(&spBCLargestRT);
}

static void spBCTrackRenderTarget(id<MTLTexture> texture, MTLTextureUsage usage) {
    if (!texture || !(usage & MTLTextureUsageRenderTarget)) return;
    uint64_t w = texture.width, h = texture.height;
    uint64_t previous = atomic_load(&spBCLargestRT);
    while (w * h > (previous >> 32) * (uint32_t)previous &&
           !atomic_compare_exchange_weak(&spBCLargestRT, &previous, (w << 32) | h)) {}
}

static bool spBCDepthFormat(MTLPixelFormat format) {
    switch (format) {
        case MTLPixelFormatDepth16Unorm: case MTLPixelFormatDepth32Float:
        case MTLPixelFormatDepth32Float_Stencil8: case MTLPixelFormatStencil8: case MTLPixelFormatX32_Stencil8:
            return true;
        default:
            return false;
    }
}

static char spBCRenderTargetKey;
@interface SPBCRenderTargetInfo : NSObject {
@public
    SPMemoryBin *bin;
    NSUInteger bytes;
}
@end
@implementation SPBCRenderTargetInfo
- (void)dealloc { SPMemoryFree(bin, 0, bytes); }
@end

static void spBCRecordRenderTarget(id<MTLTexture> texture, MTLTextureUsage usage) {
    if (!texture || (!(usage & MTLTextureUsageRenderTarget) && !spBCDepthFormat(texture.pixelFormat)) ||
        objc_getAssociatedObject(texture, &spBCRenderTargetKey)) return;
    SPBCRenderTargetInfo *info = [SPBCRenderTargetInfo new];
    SPMemoryClass category = {(unsigned)texture.width, (unsigned)texture.height,
                              (unsigned)texture.pixelFormat, (unsigned)usage, (unsigned)texture.storageMode, 0};
    info->bin = SPMemoryFind(&spBCRenderTargetHistogram, SPMemoryKey(category));
    info->bytes = texture.allocatedSize;
    SPMemoryCreate(info->bin, 0, info->bytes);
    objc_setAssociatedObject(texture, &spBCRenderTargetKey, info, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

@interface SPBCTextureInfo : NSObject {
@public
    SPBCEligibilityTexture eligibility;
}
@property (nonatomic) MTLPixelFormat requested;
@property (nonatomic) SPBCKind kind;
@property (nonatomic) BOOL root, compact;
@property (nonatomic) size_t rgbaBytes;
@property (nonatomic) NSUInteger dimensionBucket, mipBucket;
@property (nonatomic) size_t trackedBytes, standaloneAllocatedBytes, histogramAllocatedBytes;
@property (nonatomic) SPMemoryBin *histogramBin;
@property (nonatomic) MTLPixelFormat physicalFormat;
@property (nonatomic) MTLStorageMode storageMode;
@end

typedef struct {
    unsigned long long allocated, rootsCreated, rootsFreed, freed, liveBytes, standaloneAllocatedBytes, peakBytes;
    unsigned long long compactLive, compactTotal, compactAllocatedBytes, compactRGBABytes;
    unsigned long long dimensionBytes[5], mipBytes[5];
    unsigned long long liveBytesByFormat[MTLPixelFormatASTC_4x4_LDR + 1];
    unsigned long long liveBytesByStorage[MTLStorageModeMemoryless + 1];
    unsigned long long standaloneByFormat[MTLPixelFormatASTC_4x4_LDR + 1];
    unsigned long long standaloneByStorage[MTLStorageModeMemoryless + 1];
} SPBCTextureStats;
static SPBCTextureStats spBCTextureStats;

@implementation SPBCTextureInfo
- (void)dealloc {
    if (_histogramBin) SPMemoryFree(_histogramBin, _trackedBytes, _histogramAllocatedBytes);
    @synchronized ([SPBCTextureInfo class]) {
        spBCTextureStats.freed++;
        spBCTextureStats.rootsFreed += _root;
        if (_root && _compact) {
            spBCTextureStats.compactLive--;
            spBCTextureStats.compactAllocatedBytes -= _histogramAllocatedBytes;
            spBCTextureStats.compactRGBABytes -= _rgbaBytes;
        }
        spBCTextureStats.dimensionBytes[_dimensionBucket] -= _trackedBytes;
        spBCTextureStats.mipBytes[_mipBucket] -= _trackedBytes;
        spBCTextureStats.liveBytes -= _trackedBytes;
        spBCTextureStats.standaloneAllocatedBytes -= _standaloneAllocatedBytes;
        if (_physicalFormat <= MTLPixelFormatASTC_4x4_LDR) {
            spBCTextureStats.liveBytesByFormat[_physicalFormat] -= _trackedBytes;
            spBCTextureStats.standaloneByFormat[_physicalFormat] -= _standaloneAllocatedBytes;
        }
        if (_storageMode <= MTLStorageModeMemoryless) {
            spBCTextureStats.liveBytesByStorage[_storageMode] -= _trackedBytes;
            spBCTextureStats.standaloneByStorage[_storageMode] -= _standaloneAllocatedBytes;
        }
    }
}
@end

static NSString *spBCByteBreakdown(const unsigned long long *bytes, size_t count) {
    NSMutableString *result = [NSMutableString string];
    for (size_t i = 0; i < count; i++)
        if (bytes[i]) [result appendFormat:@"%zu=%llu,", i, bytes[i]];
    return result;
}

// Record backing once, at its root factory. Heap children, buffer aliases,
// IOSurfaces and texture views are outside these standalone counters.
enum { SPBCDepth, SPBCTarget, SPBCSampled, SPBCOther, SPBCUsageCount, SPBCFormatCount = 1024 };
static os_unfair_lock spBCResourceLock = OS_UNFAIR_LOCK_INIT;
static struct {
    unsigned long long buffers, noCopyBuffers, textures[SPBCUsageCount][SPBCFormatCount + 1];
} spBCResources;
static unsigned long long spBCCategoryLive[SPBCUsageCount], spBCCategoryPeak[SPBCUsageCount];
static unsigned long long spBCBufferPeak;

static char spBCResourceKey;
static _Thread_local unsigned spBCMakingStaging;

@interface SPBCResourceInfo : NSObject {
@public
    unsigned long long *counter, *category;
    NSUInteger allocatedBytes;
}
@end
@implementation SPBCResourceInfo
- (void)dealloc {
    os_unfair_lock_lock(&spBCResourceLock);
    *counter -= allocatedBytes;
    if (category) *category -= allocatedBytes;
    os_unfair_lock_unlock(&spBCResourceLock);
}
@end

static void spBCTrackResource(id<MTLResource> resource, unsigned long long *counter, NSUInteger bytes, unsigned kind) {
    if (!bytes || objc_getAssociatedObject(resource, &spBCResourceKey)) return;
    SPBCResourceInfo *info = [SPBCResourceInfo new];
    info->counter = counter;
    info->allocatedBytes = bytes;
    os_unfair_lock_lock(&spBCResourceLock);
    *counter += bytes;
    if (counter == &spBCResources.buffers) spBCBufferPeak = MAX(spBCBufferPeak, *counter);
    if (kind < SPBCUsageCount) {
        info->category = &spBCCategoryLive[kind];
        *info->category += bytes;
        spBCCategoryPeak[kind] = MAX(spBCCategoryPeak[kind], *info->category);
    }
    os_unfair_lock_unlock(&spBCResourceLock);
    objc_setAssociatedObject(resource, &spBCResourceKey, info, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

static void spBCTrackNativeTexture(id<MTLTexture> texture, MTLTextureUsage usage) {
    if (!texture || texture.heap || texture.parentTexture || texture.buffer || texture.iosurface ||
        texture.storageMode == MTLStorageModeMemoryless) return;
    NSUInteger format = texture.pixelFormat;
    unsigned kind = spBCDepthFormat(format) ? SPBCDepth :
                    usage & MTLTextureUsageRenderTarget ? SPBCTarget :
                    usage & MTLTextureUsageShaderRead ? SPBCSampled : SPBCOther;
    spBCTrackResource(texture, &spBCResources.textures[kind][MIN(format, SPBCFormatCount)], texture.allocatedSize, kind);
}

#define SP_VM_HAS(count, field) ((count) * sizeof(natural_t) >= \
    offsetof(task_vm_info_data_t, field) + sizeof(((task_vm_info_data_t *)0)->field))

static mach_msg_type_number_t spBCReadVM(task_vm_info_data_t *vm) {
    mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    return task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)vm, &count) == KERN_SUCCESS ? count : 0;
}

static bool spA16Footprint(uint64_t *footprint) {
    task_vm_info_data_t vm = {0};
    if (!SP_VM_HAS(spBCReadVM(&vm), phys_footprint)) return false;
    *footprint = vm.phys_footprint;
    return true;
}

static void spBCMemorySummary(task_vm_info_data_t vm, mach_msg_type_number_t count,
                              NSNumber *deviceBytes, unsigned long long tracked) {
    NSNumber *footprint = SP_VM_HAS(count, phys_footprint) ? @(vm.phys_footprint) : nil;
    spBCLog(@"SP_MEM phys_footprint=%@ resident_size=%@ internal=%@ compressed=%@ "
            @"deviceCurrentAllocatedSize=%@ metalTracked=%llu unexplainedEstimate=%@",
            footprint ?: @"n/a", SP_VM_HAS(count, resident_size) ? @(vm.resident_size) : @"n/a",
            SP_VM_HAS(count, internal) ? @(vm.internal) : @"n/a",
            SP_VM_HAS(count, compressed) ? @(vm.compressed) : @"n/a",
            deviceBytes ?: @"n/a", tracked,
            footprint ? @((long long)vm.phys_footprint - (long long)tracked) : @"n/a");
    malloc_statistics_t mallocStats = {0};
    malloc_zone_statistics(NULL, &mallocStats);
    spBCLog(@"SP_MALLOC inUse=%zu allocated=%zu blocks=%u",
            mallocStats.size_in_use, mallocStats.size_allocated, mallocStats.blocks_in_use);

#define SP_VM_TAG(field) (SP_VM_HAS(count, ledger_tag_##field) ? @(vm.ledger_tag_##field) : @"n/a")
#define SP_VM_FOOTPRINT_TAGS(tag) \
    spBCLog(@"SP_VM_LEDGER %s footprint=%@ footprintCompressed=%@ noFootprint=%@ noFootprintCompressed=%@", \
            #tag, SP_VM_TAG(tag##_footprint), SP_VM_TAG(tag##_footprint_compressed), \
            SP_VM_TAG(tag##_nofootprint), SP_VM_TAG(tag##_nofootprint_compressed))
    SP_VM_FOOTPRINT_TAGS(graphics);
    SP_VM_FOOTPRINT_TAGS(media);
    SP_VM_FOOTPRINT_TAGS(neural);
    spBCLog(@"SP_VM_LEDGER network nonvolatile=%@ nonvolatileCompressed=%@ volatile=%@ volatileCompressed=%@",
            SP_VM_TAG(network_nonvolatile), SP_VM_TAG(network_nonvolatile_compressed),
            SP_VM_TAG(network_volatile), SP_VM_TAG(network_volatile_compressed));
#if defined(TASK_VM_INFO_REV7_COUNT)
    spBCLog(@"SP_VM_LEDGER neural noFootprintTotal=%@ noFootprintPeak=%@",
            SP_VM_TAG(neural_nofootprint_total), SP_VM_TAG(neural_nofootprint_peak));
#endif
#undef SP_VM_FOOTPRINT_TAGS
#undef SP_VM_TAG
}

typedef struct {
    unsigned long long score, allocated;
    uint64_t key;
} SPBCTopCategory;

static void spBCHistogramSummary(const SPMemoryHistogram *histogram, bool converted) {
    SPBCTopCategory top[5] = {{0}};
    const char *prefix = converted ? "SP_BC" : "SP_RT";
    for (unsigned i = 0; i <= SPMemoryCapacity; i++) {
        const SPMemoryBin *bin = i == SPMemoryCapacity ? &histogram->overflow : &histogram->bins[i];
        SPMemorySample sample = SPMemoryRead(bin);
        if (!sample.created) continue;
        uint64_t key = atomic_load_explicit(&bin->key, memory_order_relaxed);
        SPMemoryClass c = SPMemoryClassOf(key);
        if (!key) {
            spBCLog(@"%s_HIST overflow created=%llu freed=%llu live=%llu logical=%llu allocated=%llu",
                    prefix, sample.created, sample.freed, sample.live, sample.logical, sample.allocated);
            continue;
        }
        if (converted)
            spBCLog(@"SP_BC_HIST bc=%u fmt=%u edge=%u mips=%u storage=%u usage=0x%x live=%llu freed=%llu logical=%llu allocated=%llu",
                    c.original, c.format, c.width, c.height, c.storage, c.usage,
                    sample.live, sample.freed, sample.logical, sample.allocated);
        else
            spBCLog(@"SP_RT_HIST fmt=%u size=%ux%u storage=%u usage=0x%x created=%llu live=%llu allocated=%llu",
                    c.format, c.width, c.height, c.storage, c.usage, sample.created, sample.live, sample.allocated);

        if (!sample.live) continue;
        unsigned long long score = converted ? sample.allocated : (unsigned long long)c.width * c.height;
        for (unsigned rank = 0; rank < 5; rank++) {
            if (score < top[rank].score || (score == top[rank].score && top[rank].key &&
                sample.allocated <= top[rank].allocated)) continue;
            memmove(top + rank + 1, top + rank, (4 - rank) * sizeof(*top));
            top[rank] = (SPBCTopCategory){score, sample.allocated, key};
            break;
        }
    }

    NSMutableString *line = [NSMutableString string];
    for (unsigned rank = 0; rank < 5 && top[rank].key; rank++) {
        SPMemoryClass c = SPMemoryClassOf(top[rank].key);
        if (converted)
            [line appendFormat:@" %u/%u/%u/%u/%u/%x=%llu", c.original, c.format, c.width, c.height,
                               c.storage, c.usage, top[rank].allocated];
        else
            [line appendFormat:@" %ux%u/%u/%u/%x=%llu", c.width, c.height, c.format, c.storage, c.usage,
                               top[rank].allocated];
    }
    spBCLog(@"%s_TOP%@", prefix, line.length ? line : @" empty");
}

static NSString *spA16BudgetFields(uint64_t footprint, bool measured) {
    static uint64_t peak;
    static bool failed;
    if (!measured) return @" budget=unknown";
    if (footprint > peak) peak = footprint;
    if (!failed && spA16BudgetFailed(footprint)) {
        failed = true;
        spBCLog(@"SP_A16_PROFILE budget FAIL footprintBytes=%llu",
                (unsigned long long)footprint);
    }
    return [NSString stringWithFormat:@" simulatedRemainingBytes=%lld budget=%s peakFootprintBytes=%llu",
            (long long)SP_A16_BUDGET - (long long)footprint,
            spA16BudgetState(footprint), (unsigned long long)peak];
}

static void spBCSummary(id<MTLDevice> device) {
    SPBCTextureStats textures;
    @synchronized ([SPBCTextureInfo class]) { textures = spBCTextureStats; }
    static unsigned long long previousRoots;
    unsigned long long created = textures.rootsCreated - previousRoots;
    previousRoots = textures.rootsCreated;
    os_unfair_lock_lock(&spBCDecodeLock);
    SPBCDecodeStats decode = spBCDecodeWindow, lifetime = spBCDecodeLifetime;
    spBCDecodeWindow = (SPBCDecodeStats){0};
    os_unfair_lock_unlock(&spBCDecodeLock);
    mach_timebase_info_data_t timebase;
    mach_timebase_info(&timebase);
    double tickUs = (double)timebase.numer / timebase.denom / 1000.0;

    // Take a short-lived snapshot, then query Metal without the registry lock.
    NSArray<id<MTLHeap>> *heaps;
    @synchronized (spBCHeaps) { heaps = spBCHeaps.allObjects; }
    unsigned long long heapBytes = 0, heapAllocated = 0, heapUsed = 0;
    NSUInteger allocatedSamples = 0, usedSamples = 0;
    for (id<MTLHeap> heap in heaps) {
        heapBytes += heap.size;
        if ([heap respondsToSelector:@selector(currentAllocatedSize)]) {
            heapAllocated += heap.currentAllocatedSize;
            allocatedSamples++;
        }
        if ([heap respondsToSelector:@selector(usedSize)]) {
            heapUsed += heap.usedSize;
            usedSamples++;
        }
    }

    static unsigned long long heapAllocatedPeak;
    heapAllocatedPeak = MAX(heapAllocatedPeak, heapAllocated);
    task_vm_info_data_t vm = {0};
    mach_msg_type_number_t vmCount = spBCReadVM(&vm);
    bool haveFootprint = SP_VM_HAS(vmCount, phys_footprint);
    uint64_t footprint = vm.phys_footprint;
    NSNumber *deviceBytes = [device respondsToSelector:@selector(currentAllocatedSize)] ? @(device.currentAllocatedSize) : nil;
    unsigned long long stagingAllocated = atomic_load(&spBCStagingAllocatedLive);
    NSMutableString *formats = [NSMutableString string];
    NSMutableString *unsupported = [NSMutableString string];
    for (unsigned i = 0; i < sizeof spBCFormats / sizeof *spBCFormats; i++) {
        unsigned long long n = atomic_load(&spBCFormats[i]);
        if (n) [formats appendFormat:@"%u=%llu,", i + 130, n];
    }
    for (unsigned i = 0; i < SPBCUnsupportedCount; i++) {
        unsigned long long n = atomic_load(&spBCUnsupported[i]);
        if (n) [unsupported appendFormat:@"%u=%llu,", i, n];
    }
    NSCondition *condition = spBCStagingCondition();
    [condition lock];
    SPBCStaging staging = spBCStaging;
    [condition unlock];
    // Keep the legacy failure key for allocation failures. Soft-limit hits
    // can now complete successfully and are reported separately.
    unsigned long long metalFailures = atomic_load(&spBCMetalAllocationFailures);
    unsigned long long cpuFailures = atomic_load(&spBCCPUAllocationFailures);
    spBCLog(@"SP_BC_FALLBACK summary textures=%llu textureFrees=%llu textureLive=%llu textureLiveBytes=%llu "
            @"sizingQueries=%llu mipgenBC=%llu formats=%@ compressed=%llu decoded=%llu stagingLiveBytes=%llu stagingPeakBytes=%llu "
            @"stagingReserved=%llu stagingReservedPeak=%llu decodeTicks=%llu maxDecodeTicks=%llu unsupported=%@ "
            @"stagingFailures=%llu textureFailures=%llu heaps=%lu heapBytes=%llu "
            @"heapCurrentAllocatedSize=%llu heapAllocatedSamples=%lu heapUsedSize=%llu heapUsedSamples=%lu "
            @"deviceCurrentAllocatedSize=%@ phys_footprint=%@ os_proc_available_memory=%zu "
            @"stagingLimitHits=%llu metalAllocationFailures=%llu cpuAllocationFailures=%llu layoutFailures=%llu "
            @"dropped=%llu pendingUploads=%llu pendingBytes=%llu inFlightUploads=%llu inFlightBytes=%llu "
            @"scratchBytes=%llu overLimit=%llu overLimitBytes=%llu "
            @"textureLiveBytesByPhysicalFormat=%@ textureLiveBytesByStorageMode=%@ "
            @"textureStandaloneAllocatedBytes=%llu stagingAllocatedLiveBytes=%llu stagingAllocatedPeakBytes=%llu%@",
            textures.allocated, textures.freed, textures.allocated - textures.freed, textures.liveBytes,
            atomic_load(&spBCSizingQueries), atomic_load(&spBCMipgenCount), formats, atomic_load(&spBCCompressed), atomic_load(&spBCDecoded),
            atomic_load(&spBCStagingLive),
            atomic_load(&spBCStagingPeak), SPBCStagingReserved(&staging), staging.reservedPeak,
            lifetime.total, lifetime.max, unsupported,
            metalFailures + cpuFailures, atomic_load(&spBCTextureFailures), (unsigned long)heaps.count,
            heapBytes, heapAllocated, (unsigned long)allocatedSamples, heapUsed, (unsigned long)usedSamples,
            deviceBytes ?: @"n/a",
            haveFootprint ? @(footprint) : @"n/a", os_proc_available_memory(),
            staging.limitHits, metalFailures, cpuFailures, atomic_load(&spBCLayoutFailures),
            atomic_load(&spBCDropped), staging.pending.uploads, staging.pending.bytes, staging.inFlight.uploads,
            staging.inFlight.bytes, staging.scratchBytes, staging.overLimit, staging.overLimitBytes,
            spBCByteBreakdown(textures.liveBytesByFormat, sizeof textures.liveBytesByFormat / sizeof *textures.liveBytesByFormat),
            spBCByteBreakdown(textures.liveBytesByStorage, sizeof textures.liveBytesByStorage / sizeof *textures.liveBytesByStorage),
            textures.standaloneAllocatedBytes, stagingAllocated,
            atomic_load(&spBCStagingAllocatedPeak),
            spA16Profile() ? spA16BudgetFields(footprint, haveFootprint) : @"");

    // Independent snapshots. The device total includes tracked Metal allocations.
    // Logical converted bytes and heap used size describe backing already counted.
    unsigned long long native[SPBCUsageCount][SPBCFormatCount + 1], buffers, bufferPeak, noCopy, peaks[SPBCUsageCount];
    os_unfair_lock_lock(&spBCResourceLock);
    memcpy(native, spBCResources.textures, sizeof native);
    memcpy(peaks, spBCCategoryPeak, sizeof peaks);
    buffers = spBCResources.buffers;
    bufferPeak = spBCBufferPeak;
    noCopy = spBCResources.noCopyBuffers;
    os_unfair_lock_unlock(&spBCResourceLock);
    spBCLog(@"SP_BC_FALLBACK composition phase=%s newConverted=%llu decodeTiles=%llu "
            @"decodeTotalUs=%.1f decodeMeanUs=%.1f decodeMaxUs=%.1f "
            @"convertedStandaloneByFormat=%@ convertedStandaloneByStorage=%@ "
            @"nativeStandaloneDepth=%@ nativeStandaloneRT=%@ nativeStandaloneSampled=%@ nativeStandaloneOther=%@ "
            @"convertedRootsCreated=%llu convertedRootsFreed=%llu convertedPeakBytes=%llu "
            @"convertedByMaxEdge_256_512_1024_2048_larger=%@ convertedByMipCount_1_4_8_12_more=%@ "
            @"nativePeakDepthRTSampledOther=%llu,%llu,%llu,%llu "
            @"pendingAtPeak=%llu inFlightAtPeak=%llu scratchAtPeak=%llu pendingLimitHits=%llu "
            @"scratchCacheBytes=%u scratchCacheHits=%llu "
            @"uploadCBs=%llu maxUploadsPerCB=%llu maxEncodeToCommitUs=%.1f "
            @"gameStandaloneBufferAllocatedBytes=%llu gameStandaloneBufferPeak=%llu gameNoCopyBufferLogicalBytes=%llu "
            @"heapAllocatedSamplePeak=%llu shimCompressedCopyBytes=0",
            created ? "loading-resources" : "no-new-resources", created, decode.count,
            decode.total * tickUs, decode.count ? decode.total * tickUs / decode.count : 0.0, decode.max * tickUs,
            spBCByteBreakdown(textures.standaloneByFormat, MTLPixelFormatASTC_4x4_LDR + 1),
            spBCByteBreakdown(textures.standaloneByStorage, MTLStorageModeMemoryless + 1),
            spBCByteBreakdown(native[SPBCDepth], SPBCFormatCount + 1),
            spBCByteBreakdown(native[SPBCTarget], SPBCFormatCount + 1),
            spBCByteBreakdown(native[SPBCSampled], SPBCFormatCount + 1),
            spBCByteBreakdown(native[SPBCOther], SPBCFormatCount + 1),
            textures.rootsCreated, textures.rootsFreed, textures.peakBytes,
            spBCByteBreakdown(textures.dimensionBytes, 5), spBCByteBreakdown(textures.mipBytes, 5),
            peaks[SPBCDepth], peaks[SPBCTarget], peaks[SPBCSampled], peaks[SPBCOther],
            staging.pendingAtPeak, staging.inFlightAtPeak, staging.scratchAtPeak, staging.pendingLimitHits,
            atomic_load(&spBCScratchCaches) * SPBCScratchCacheSize, atomic_load(&spBCScratchCacheHits),
            atomic_load(&spBCUploadBatchCount), atomic_load(&spBCUploadBatchMax),
            atomic_load(&spBCUploadBatchAgeMax) * tickUs,
            buffers, bufferPeak, noCopy, heapAllocatedPeak);
    unsigned long long tracked = textures.standaloneAllocatedBytes + buffers + stagingAllocated + heapAllocated;
    for (unsigned kind = 0; kind < SPBCUsageCount; kind++)
        for (unsigned format = 0; format <= SPBCFormatCount; format++) tracked += native[kind][format];
    spBCMemorySummary(vm, vmCount, deviceBytes, tracked);
    spBCLog(@"SP_BC_STAGING pending=%llu inFlight=%llu pendingPeak=%llu atPeakPending=%llu atPeakInFlight=%llu",
            staging.pending.bytes, staging.inFlight.bytes, staging.pendingPeak,
            staging.pendingAtPeak, staging.inFlightAtPeak);
    spBCLog(@"SP_BC_BATCH maxBytes=%llu uploadsAtMaxBytes=%llu maxUploads=%llu meanUploadBytes=%.0f "
            @"allocationsBelow64KiB=%llu paddingBytes=%llu",
            staging.maxBatchBytes, staging.uploadsAtMaxBatch, atomic_load(&spBCUploadBatchMax),
            staging.batchUploads ? (double)staging.batchBytes / staging.batchUploads : 0.0,
            atomic_load(&spBCSmallStagingAllocations), atomic_load(&spBCStagingPadding));
    if (spBCCompactActive(device)) {
        unsigned long long opaque = atomic_load(&spBCCompactOpaque), punch = atomic_load(&spBCCompactPunch);
        double ms = atomic_load(&spBCCompactTicks) * tickUs / 1000.0;
        double mib = (opaque + punch) * (double)SPBCASTCBlockBytes / (1024 * 1024);
        NSMutableString *rejects = [NSMutableString string];
        for (unsigned op = 0; op < SPBCUnsupportedCount; op++) {
            unsigned long long count = atomic_load(&spBCCompactRejects[op]);
            if (count) [rejects appendFormat:@"%s%s=%llu", rejects.length ? "," : "",
                                             spBCCompactOperations[op], count];
        }
        spBCLog(@"SP_BC_COMPACT live=%llu total=%llu opaque=%llu punch=%llu astcAllocated=%llu "
                @"rgbaLayout=%llu savedEstimate=%lld transcodeMs=%.3f msPerOutputMiB=%.3f rejects=%@",
                textures.compactLive, textures.compactTotal, opaque, punch, textures.compactAllocatedBytes,
                textures.compactRGBABytes, (long long)textures.compactRGBABytes - (long long)textures.compactAllocatedBytes,
                ms, mib ? ms / mib : 0.0, rejects.length ? rejects : @"0");
    }
    if (spBCEligibility.enabled) {
        char line[1024];
        SPBCEligibilityLog(&spBCEligibility, line, sizeof line);
        spBCLog(@"%s", line);
    }
    spBCHistogramSummary(&spBCTextureHistogram, true);
    spBCHistogramSummary(&spBCRenderTargetHistogram, false);
}

static void spBCStartSummary(id<MTLDevice> device) {
    // One default device is installed by the generated shim. Keep the timer for
    // the process lifetime so an idle period still reports releases.
    static dispatch_source_t timer;
    __weak id<MTLDevice> weakDevice = device;
    timer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0,
                                   dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
    uint64_t interval = 5 * NSEC_PER_SEC;
    dispatch_source_set_timer(timer, dispatch_time(DISPATCH_TIME_NOW, interval), interval, NSEC_PER_SEC);
    dispatch_source_set_event_handler(timer, ^{
        @autoreleasepool { spBCSummary(weakDevice); }
    });
    dispatch_resume(timer);
}

static void spBCReject(SPBCUnsupported operation, SEL selector, MTLPixelFormat format, const char *reason) {
    if (atomic_fetch_add(&spBCUnsupported[operation], 1) == 0)
        spBCLog(@"SP_BC_FALLBACK unsupported op=%u selector=%s format=%lu reason=%s",
                (unsigned)operation, sel_getName(selector), (unsigned long)format, reason);
}

static void spBCRejectTexture(SPBCTextureInfo *info, SPBCUnsupported operation, SEL selector,
                              MTLPixelFormat format, const char *reason) {
    if (info.compact && atomic_fetch_add(&spBCCompactRejects[operation], 1) == 0)
        spBCLog(@"SP_BC_COMPACT reject op=%s selector=%s format=%lu reason=%s",
                spBCCompactOperations[operation], sel_getName(selector), (unsigned long)format, reason);
    spBCReject(operation, selector, format, reason);
}

static void spBCRecordDecode(SPBCKind kind, SPBCTile tile, uint64_t ticks) {
    atomic_fetch_add(&spBCCompressed, SPBCBlockCount(tile.size.width) *
                     SPBCBlockCount(tile.size.height) * SPBCBlockBytes(kind));
    atomic_fetch_add(&spBCDecoded, tile.size.width * tile.size.height * SPBCTexelBytes(kind));
    os_unfair_lock_lock(&spBCDecodeLock);
    spBCDecodeLifetime.total += ticks;
    if (ticks > spBCDecodeLifetime.max) spBCDecodeLifetime.max = ticks;
    spBCDecodeWindow.count++;
    spBCDecodeWindow.total += ticks;
    if (ticks > spBCDecodeWindow.max) spBCDecodeWindow.max = ticks;
    os_unfair_lock_unlock(&spBCDecodeLock);
}

// --- Callers inside the shared cache are the system's own code ---------------

static uintptr_t cacheStart = UINTPTR_MAX, cacheEnd;
static void findSharedCache(void) {
    for (uint32_t i = 0; i < _dyld_image_count(); i++) {
        const struct mach_header_64 *header = (const struct mach_header_64 *)_dyld_get_image_header(i);
        if (!header || header->magic != MH_MAGIC_64 || !(header->flags & MH_DYLIB_IN_CACHE)) continue;
        const struct load_command *command = (const struct load_command *)(header + 1);
        for (uint32_t c = 0; c < header->ncmds; c++, command = (const struct load_command *)((const char *)command + command->cmdsize)) {
            if (command->cmd != LC_SEGMENT_64) continue;
            const struct segment_command_64 *segment = (const struct segment_command_64 *)command;
            if (strcmp(segment->segname, SEG_TEXT)) continue;
            uintptr_t start = (uintptr_t)header, end = start + (uintptr_t)segment->vmsize;
            if (start < cacheStart) cacheStart = start;
            if (end > cacheEnd) cacheEnd = end;
        }
    }
}
static bool calledBySystem(void *returnAddress) {
    uintptr_t address = (uintptr_t)ptrauth_strip(returnAddress, ptrauth_key_return_address);
    return address >= cacheStart && address < cacheEnd;
}

// --- Which textures are converted --------------------------------------------

static char infoKey;
enum { MaxSubclasses = 32 };
// Entries are immutable after publication via subclassCount.
static Class subclasses[MaxSubclasses];
static atomic_uint subclassCount;


static SPBCTextureInfo *infoOf(id texture) {
    if (!texture) return nil;
    Class cls = object_getClass(texture);
    unsigned count = atomic_load(&subclassCount);
    for (unsigned i = 0; i < count; i++)
        if (subclasses[i] == cls) return objc_getAssociatedObject(texture, &infoKey);
    return nil;
}
// The real class's implementation of a selector we override in the subclass.
static IMP superIMP(id self, SEL selector) {
    return class_getMethodImplementation(class_getSuperclass(object_getClass(self)), selector);
}
// Our overrides call the real implementation; anything it sends back to the
// texture is the system's business and passes straight through.
static _Thread_local unsigned insideTexture;

static MTLPixelFormat texturePixelFormat(id self, SEL selector) {
    MTLPixelFormat (*real)(id, SEL) = (MTLPixelFormat (*)(id, SEL))superIMP(self, selector);
    if (insideTexture || calledBySystem(__builtin_return_address(0))) return real(self, selector);
    SPBCTextureInfo *info = objc_getAssociatedObject(self, &infoKey);
    return info ? info.requested : real(self, selector);
}
static Class textureClass(id self, SEL selector) {   // as KVO does: hide the subclass
    (void)selector;
    return class_getSuperclass(object_getClass(self));
}

typedef void (*ReplaceRegion)(id, SEL, MTLRegion, NSUInteger, NSUInteger, const void *, NSUInteger, NSUInteger);
static SEL replaceSlice(void) { return @selector(replaceRegion:mipmapLevel:slice:withBytes:bytesPerRow:bytesPerImage:); }

static SPBCSize spBCSize(MTLSize size) {
    return (SPBCSize){size.width, size.height, size.depth};
}
static SPBCOrigin spBCOrigin(MTLOrigin origin) {
    return (SPBCOrigin){origin.x, origin.y, origin.z};
}
static MTLRegion spBCPart(MTLOrigin origin, SPBCTile tile) {
    return MTLRegionMake3D(origin.x + tile.origin.x, origin.y + tile.origin.y, origin.z + tile.origin.z,
                           tile.size.width, tile.size.height, 1);
}

static bool spBCRegion(id<MTLTexture> texture, NSUInteger level, NSUInteger slice, SPBCSize *mip) {
    if (level >= texture.mipmapLevelCount || !SPBCValidSlice(texture.textureType, texture.arrayLength, slice))
        return false;
    *mip = SPBCMipSize((SPBCSize){texture.width, texture.height, texture.depth}, level);
    return true;
}

enum { SPBCTileLimit = 4 * 1024 * 1024 };

static void spBCReserve(SPBCStagingReservation *reservation, size_t bytes, NSDate *deadline) {
    NSCondition *condition = spBCStagingCondition();
    [condition lock];
    if (!SPBCStagingFits(&spBCStaging, bytes)) {
        spBCStaging.limitHits++;
        if (spBCStaging.pending.bytes > SPBCStagingLimit ||
            bytes > SPBCStagingLimit - spBCStaging.pending.bytes) spBCStaging.pendingLimitHits++;
        // Only committed uploads can make progress while this encoder waits.
        // The condition releases its lock while asleep and shares one deadline
        // across the whole upload, including any allocation retry.
        while (!SPBCStagingFits(&spBCStaging, bytes) && SPBCStagingCanWait(&spBCStaging, bytes)) {
            if (![condition waitUntilDate:deadline]) break;
        }
    }
    SPBCStagingReserve(&spBCStaging, reservation, bytes);
    [condition unlock];
}

static void spBCDrop(SEL selector, const char *reason) {
    unsigned long long count = atomic_fetch_add(&spBCDropped, 1) + 1;
    if (!(count & (count - 1)))
        spBCLog(@"SP_BC_FALLBACK upload dropped selector=%s reason=%s count=%llu",
                sel_getName(selector), reason, count);
}

static void spBCDropLayout(SEL selector) {
    atomic_fetch_add(&spBCLayoutFailures, 1);
    spBCDrop(selector, "invalid upload layout");
}

static bool spBCNextUploadTile(SPBCKind kind, bool compact, SPBCSize size, size_t alignment,
                               SPBCOrigin *cursor, SPBCTile *tile) {
    if (compact) return SPBCNextASTCTile(size, SPBCTileLimit, cursor, tile);
    return SPBCNextTile(kind, size, alignment, SPBCTileLimit, cursor, tile);
}

static bool spBCConvertTile(SPBCKind kind, bool compact, const uint8_t *source, SPBCLayout layout,
                            SPBCTile tile, uint8_t *target) {
    size_t offset = layout.offset + tile.origin.z * layout.image +
                    (tile.origin.y / 4) * layout.row + (tile.origin.x / 4) * SPBCBlockBytes(kind);
    uint64_t start = mach_absolute_time();
    if (compact) {
        size_t punch;
        if (!SPBC1RectToASTCCounted(source + offset, layout.row, tile.size.width, tile.size.height,
                                   target, tile.row, &punch)) return false;
        uint64_t ticks = mach_absolute_time() - start;
        size_t blocks = SPBCBlockCount(tile.size.width) * SPBCBlockCount(tile.size.height);
        atomic_fetch_add_explicit(&spBCCompactTicks, ticks, memory_order_relaxed);
        atomic_fetch_add_explicit(&spBCCompactOpaque, blocks - punch, memory_order_relaxed);
        atomic_fetch_add_explicit(&spBCCompactPunch, punch, memory_order_relaxed);
        return true;
    }
    bool ok = SPBCDecodeRect(kind, source + offset, layout.row, (uint32_t)tile.size.width,
                             (uint32_t)tile.size.height, target, tile.row);
    if (ok) spBCRecordDecode(kind, tile, mach_absolute_time() - start);
    return ok;
}

typedef struct {
    uint8_t *bytes;
    bool busy, purge, claimed;
} SPBCScratchSlot;

static os_unfair_lock spBCScratchLock = OS_UNFAIR_LOCK_INIT;
static SPBCScratchSlot spBCScratchSlots[SPBCScratchCacheThreads];

static size_t spBCFreeScratchSlot(SPBCScratchSlot *slot) {
    if (!slot->bytes) return 0;
    free(slot->bytes);
    slot->bytes = NULL;
    slot->purge = false;
    atomic_fetch_sub(&spBCScratchCaches, 1);
    return SPBCScratchCacheSize;
}

static void spBCFreeScratchCache(void *cache) {
    os_unfair_lock_lock(&spBCScratchLock);
    SPBCScratchSlot *slot = cache;
    spBCFreeScratchSlot(slot);
    slot->claimed = false;
    os_unfair_lock_unlock(&spBCScratchLock);
}

static uint8_t *spBCScratch(size_t bytes, SPBCScratchSlot **cached) {
    *cached = NULL;
    if (bytes > SPBCScratchCacheSize) return malloc(bytes);

    static pthread_key_t key;
    static bool haveKey;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ haveKey = pthread_key_create(&key, spBCFreeScratchCache) == 0; });
    if (!haveKey) return malloc(bytes);

    os_unfair_lock_lock(&spBCScratchLock);
    SPBCScratchSlot *slot = pthread_getspecific(key);
    // The key owns its slot until that thread exits, even after a trim.
    if (!slot) {
        for (unsigned i = 0; i < SPBCScratchCacheThreads; i++) {
            if (spBCScratchSlots[i].claimed) continue;
            if (!pthread_setspecific(key, &spBCScratchSlots[i])) {
                slot = &spBCScratchSlots[i];
                slot->claimed = true;
            }
            break;
        }
    }
    if (slot && !slot->busy) {
        if (slot->bytes) atomic_fetch_add(&spBCScratchCacheHits, 1);
        else {
            slot->bytes = malloc(SPBCScratchCacheSize);
            if (slot->bytes) atomic_fetch_add(&spBCScratchCaches, 1);
        }
        if (slot->bytes) {
            slot->busy = true;
            *cached = slot;
        }
    }
    uint8_t *result = *cached ? (*cached)->bytes : NULL;
    os_unfair_lock_unlock(&spBCScratchLock);
    return result ?: malloc(bytes);
}

static void spBCReleaseScratch(uint8_t *bytes, SPBCScratchSlot *slot) {
    if (!slot) {
        free(bytes);
        return;
    }
    os_unfair_lock_lock(&spBCScratchLock);
    slot->busy = false;
    size_t purged = slot->purge ? spBCFreeScratchSlot(slot) : 0;
    os_unfair_lock_unlock(&spBCScratchLock);
    if (purged) spBCLog(@"SP_MEM_TRIM scratchDeferredFreed=%zu", purged);
}

static size_t spBCTrimScratch(size_t *deferred) {
    size_t freed = 0;
    os_unfair_lock_lock(&spBCScratchLock);
    for (unsigned i = 0; i < SPBCScratchCacheThreads; i++) {
        SPBCScratchSlot *slot = &spBCScratchSlots[i];
        if (slot->busy) {
            slot->purge = true;
            *deferred += SPBCScratchCacheSize;
        } else {
            freed += spBCFreeScratchSlot(slot);
        }
    }
    os_unfair_lock_unlock(&spBCScratchLock);
    return freed;
}

static void spBCStartMemoryPressure(void) {
    static dispatch_source_t source;
    source = dispatch_source_create(DISPATCH_SOURCE_TYPE_MEMORYPRESSURE, 0,
                                    DISPATCH_MEMORYPRESSURE_WARN | DISPATCH_MEMORYPRESSURE_CRITICAL,
                                    dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
    if (!source) return;
    dispatch_source_set_event_handler(source, ^{
        @autoreleasepool {
            unsigned long event = dispatch_source_get_data(source);
            size_t deferred = 0;
            size_t scratch = spBCTrimScratch(&deferred);
            spBCLog(@"SP_MEM_TRIM event=0x%lx scratchFreed=%zu scratchDeferred=%zu",
                    event, scratch, deferred);
        }
    });
    dispatch_resume(source);
}

static void uploadBC(id<MTLTexture> texture, SEL selector, SPBCTextureInfo *info, MTLRegion region,
                     NSUInteger level, NSUInteger slice, const void *source,
                     NSUInteger row, NSUInteger image, bool implicitImage) {
    if (texture.storageMode == MTLStorageModePrivate) {
        spBCRejectTexture(info, implicitImage ? SPBCPrivateReplace : SPBCPrivateReplaceSlice, selector, info.requested,
                          "Private texture requires a blit upload");
        spBCDrop(selector, "private texture");
        return;
    }
    size_t rows = SPBCBlockCount(region.size.height);
    if (implicitImage && (!rows || row > SIZE_MAX / rows)) {
        spBCRejectTexture(info, SPBCReplace, selector, info.requested, "invalid implicit image pitch");
        spBCDropLayout(selector);
        return;
    }
    if (implicitImage) image = row * rows;
    SPBCSize mip;
    SPBCLayout layout;
    if (!source || !spBCRegion(texture, level, slice, &mip) ||
        !SPBCMakeLayout(info.kind, mip, spBCOrigin(region.origin), spBCSize(region.size), 0, row, image, &layout)) {
        spBCRejectTexture(info, implicitImage ? SPBCReplace : SPBCReplaceSlice, selector, info.requested,
                          "invalid region or pitch");
        spBCDropLayout(selector);
        return;
    }
    if (spBCEligibility.enabled)
        SPBCEligibilityBlocks(&spBCEligibility, &info->eligibility, (const uint8_t *)source, layout.row,
                              region.origin.x, region.origin.y, layout.size.width, layout.size.height,
                              level, slice);
    SPBCOrigin cursor = {0};
    SPBCTile tile;
    if (!spBCNextUploadTile(info.kind, info.compact, layout.size, 1, &cursor, &tile)) {
        spBCDropLayout(selector);
        return;
    }
    size_t capacity = tile.bytes;
    SPBCScratchSlot *cached;
    uint8_t *scratch = spBCScratch(capacity, &cached);
    if (!scratch) {
        atomic_fetch_add(&spBCCPUAllocationFailures, 1);
        spBCDrop(selector, "CPU scratch allocation failed");
        return;
    }
    // One synchronous scratch tile is reused across the whole replaceRegion.
    NSCondition *condition = spBCStagingCondition();
    [condition lock];
    SPBCStagingAddScratch(&spBCStaging, capacity);
    [condition unlock];
    ReplaceRegion real = (ReplaceRegion)superIMP(texture, replaceSlice());
    do {
        if (!spBCConvertTile(info.kind, info.compact, source, layout, tile, scratch)) {
            spBCDropLayout(selector);
            break;
        }
        MTLRegion part = spBCPart(region.origin, tile);
        insideTexture++;
        real(texture, replaceSlice(), part, level, slice, scratch, tile.row,
             texture.textureType == MTLTextureType3D ? tile.bytes : 0);
        insideTexture--;
    } while (spBCNextUploadTile(info.kind, info.compact, layout.size, 1, &cursor, &tile));
    spBCReleaseScratch(scratch, cached);
    [condition lock];
    SPBCStagingReleaseScratch(&spBCStaging, capacity);
    [condition unlock];
}

static void textureReplaceSlice(id self, SEL selector, MTLRegion region, NSUInteger level, NSUInteger slice,
                                const void *bytes, NSUInteger row, NSUInteger image) {
    if (insideTexture || calledBySystem(__builtin_return_address(0))) {
        ((ReplaceRegion)superIMP(self, selector))(self, selector, region, level, slice, bytes, row, image);
        return;
    }
    @autoreleasepool {
        uploadBC(self, selector, infoOf(self), region, level, slice, bytes, row, image, false);
    }
}
static void textureReplace(id self, SEL selector, MTLRegion region, NSUInteger level, const void *bytes, NSUInteger row) {
    if (insideTexture || calledBySystem(__builtin_return_address(0))) {
        ((void (*)(id, SEL, MTLRegion, NSUInteger, const void *, NSUInteger))superIMP(self, selector))
            (self, selector, region, level, bytes, row);
        return;
    }
    @autoreleasepool {
        uploadBC(self, selector, infoOf(self), region, level, 0, bytes, row, 0, true);
    }
}

static void textureGetSlice(id self, SEL selector, void *bytes, NSUInteger row, NSUInteger image,
                            MTLRegion region, NSUInteger level, NSUInteger slice) {
    if (insideTexture || calledBySystem(__builtin_return_address(0))) {
        ((void (*)(id, SEL, void *, NSUInteger, NSUInteger, MTLRegion, NSUInteger, NSUInteger))superIMP(self, selector))
            (self, selector, bytes, row, image, region, level, slice);
        return;
    }
    SPBCTextureInfo *info = infoOf(self);
    spBCRejectTexture(info, SPBCReadSlice, selector, info.requested, "BC readback needs an encoder");
}
static void textureGet(id self, SEL selector, void *bytes, NSUInteger row, MTLRegion region, NSUInteger level) {
    if (insideTexture || calledBySystem(__builtin_return_address(0))) {
        ((void (*)(id, SEL, void *, NSUInteger, MTLRegion, NSUInteger))superIMP(self, selector))
            (self, selector, bytes, row, region, level);
        return;
    }
    SPBCTextureInfo *info = infoOf(self);
    spBCRejectTexture(info, SPBCRead, selector, info.requested, "BC readback needs an encoder");
}

static id converted(id<MTLTexture> texture, MTLPixelFormat requested, bool view);
typedef id (*ViewFormat)(id, SEL, MTLPixelFormat) RETAINED;
typedef id (*ViewRange)(id, SEL, MTLPixelFormat, MTLTextureType, NSRange, NSRange) RETAINED;
typedef id (*ViewSwizzle)(id, SEL, MTLPixelFormat, MTLTextureType, NSRange, NSRange, MTLTextureSwizzleChannels) RETAINED;
typedef id (*CreateWith)(id, SEL, id) RETAINED;
typedef id (*CreateAtOffset)(id, SEL, id, NSUInteger) RETAINED;
typedef id (*SPBCSurfaceFactory)(id, SEL, id, IOSurfaceRef, NSUInteger) RETAINED;
typedef id (*SPBCBufferTextureFactory)(id, SEL, id, NSUInteger, NSUInteger) RETAINED;

static MTLPixelFormat spBCCompactFormat(MTLPixelFormat requested) {
    return requested == MTLPixelFormatBC1_RGBA_sRGB ? MTLPixelFormatASTC_4x4_sRGB : MTLPixelFormatASTC_4x4_LDR;
}

static MTLPixelFormat spBCViewFormat(id texture, MTLPixelFormat requested) {
    return infoOf(texture).compact ? spBCCompactFormat(requested) : (MTLPixelFormat)SPBCDecodedPixelFormat(requested);
}

// sRGB and linear variants of the same block encoding can alias the same texels.
static bool spBCViewAllowed(id texture, SEL selector, MTLPixelFormat format, SPBCUnsupported operation) {
    SPBCTextureInfo *info = infoOf(texture);
    if (SPBCKindOfPixelFormat(format) == info.kind) return true;
    spBCRejectTexture(info, operation, selector, format, "view would reinterpret BC storage");
    return false;
}

static id textureView(id self, SEL selector, MTLPixelFormat format) RETAINED;
static id textureView(id self, SEL selector, MTLPixelFormat format) {
    ViewFormat real = (ViewFormat)superIMP(self, selector);
    if (insideTexture || calledBySystem(__builtin_return_address(0))) return real(self, selector, format);
    if (!spBCViewAllowed(self, selector, format, SPBCView)) return nil;
    MTLPixelFormat stored = spBCViewFormat(self, format);
    insideTexture++; id view = real(self, selector, (MTLPixelFormat)stored); insideTexture--;
    return converted(view, format, true);
}
static id textureViewRange(id self, SEL selector, MTLPixelFormat format, MTLTextureType type, NSRange levels, NSRange slices) RETAINED;
static id textureViewRange(id self, SEL selector, MTLPixelFormat format, MTLTextureType type, NSRange levels, NSRange slices) {
    ViewRange real = (ViewRange)superIMP(self, selector);
    if (insideTexture || calledBySystem(__builtin_return_address(0))) return real(self, selector, format, type, levels, slices);
    if (!spBCViewAllowed(self, selector, format, SPBCViewRange)) return nil;
    MTLPixelFormat stored = spBCViewFormat(self, format);
    insideTexture++; id view = real(self, selector, (MTLPixelFormat)stored, type, levels, slices); insideTexture--;
    return converted(view, format, true);
}
static id textureViewSwizzle(id self, SEL selector, MTLPixelFormat format, MTLTextureType type, NSRange levels, NSRange slices,
                             MTLTextureSwizzleChannels swizzle) RETAINED;
static id textureViewSwizzle(id self, SEL selector, MTLPixelFormat format, MTLTextureType type, NSRange levels, NSRange slices,
                             MTLTextureSwizzleChannels swizzle) {
    ViewSwizzle real = (ViewSwizzle)superIMP(self, selector);
    if (insideTexture || calledBySystem(__builtin_return_address(0))) return real(self, selector, format, type, levels, slices, swizzle);
    if (!spBCViewAllowed(self, selector, format, SPBCViewSwizzle)) return nil;
    MTLPixelFormat stored = spBCViewFormat(self, format);
    insideTexture++; id view = real(self, selector, (MTLPixelFormat)stored, type, levels, slices, swizzle); insideTexture--;
    return converted(view, format, true);
}
static id textureViewDescriptor(id self, SEL selector, id descriptor) RETAINED;
static id textureViewDescriptor(id self, SEL selector, id descriptor) {
    CreateWith real = (CreateWith)superIMP(self, selector);
    if (insideTexture || calledBySystem(__builtin_return_address(0))) return real(self, selector, descriptor);
    if (!descriptor) return real(self, selector, descriptor);
    // Use the runtime selector so older SDKs do not need the descriptor declaration.
    MTLPixelFormat (*getFormat)(id, SEL) = (void *)objc_msgSend;
    void (*setFormat)(id, SEL, MTLPixelFormat) = (void *)objc_msgSend;
    MTLPixelFormat format = getFormat(descriptor, @selector(pixelFormat));
    if (format == MTLPixelFormatInvalid) format = infoOf(self).requested;
    if (!spBCViewAllowed(self, selector, format, SPBCViewDescriptor)) return nil;
    id copy = [descriptor copy];
    setFormat(copy, @selector(setPixelFormat:), spBCViewFormat(self, format));
    insideTexture++;
    id result = real(self, selector, copy);
    insideTexture--;
    return converted(result, format, true);
}

static Class subclassFor(Class base) {
    unsigned count = atomic_load(&subclassCount);
    for (unsigned i = 0; i < count; i++) if (subclasses[i] == base) return base;   // already ours
    for (unsigned i = 0; i < count; i++) if (class_getSuperclass(subclasses[i]) == base) return subclasses[i];
    @synchronized ([SPBCTextureInfo class]) {
        count = atomic_load(&subclassCount);
        for (unsigned i = 0; i < count; i++) if (class_getSuperclass(subclasses[i]) == base) return subclasses[i];
        if (count == MaxSubclasses) return Nil;
        NSString *name = [NSString stringWithFormat:@"SPBCTexture_%s", class_getName(base)];
        Class cls = objc_allocateClassPair(base, name.UTF8String, 0);
        if (!cls) return Nil;
        struct { SEL selector; IMP implementation; } methods[] = {
            { @selector(pixelFormat), (IMP)texturePixelFormat },
            { @selector(class), (IMP)textureClass },
            { @selector(replaceRegion:mipmapLevel:withBytes:bytesPerRow:), (IMP)textureReplace },
            { replaceSlice(), (IMP)textureReplaceSlice },
            { @selector(getBytes:bytesPerRow:fromRegion:mipmapLevel:), (IMP)textureGet },
            { @selector(getBytes:bytesPerRow:bytesPerImage:fromRegion:mipmapLevel:slice:), (IMP)textureGetSlice },
            { @selector(newTextureViewWithPixelFormat:), (IMP)textureView },
            { @selector(newTextureViewWithPixelFormat:textureType:levels:slices:), (IMP)textureViewRange },
            { @selector(newTextureViewWithPixelFormat:textureType:levels:slices:swizzle:), (IMP)textureViewSwizzle },
            { NSSelectorFromString(@"newTextureViewWithDescriptor:"), (IMP)textureViewDescriptor },
        };
        for (size_t i = 0; i < sizeof methods / sizeof *methods; i++) {
            Method method = class_getInstanceMethod(base, methods[i].selector);
            if (method) class_addMethod(cls, methods[i].selector, methods[i].implementation, method_getTypeEncoding(method));
        }
        objc_registerClassPair(cls);
        subclasses[count] = cls;
        atomic_store(&subclassCount, count + 1);
        return cls;
    }
}

static id converted(id<MTLTexture> texture, MTLPixelFormat requested, bool view) {
    Class cls = texture ? subclassFor(object_getClass(texture)) : Nil;
    if (!cls) {
        unsigned long long count = atomic_fetch_add(&spBCTextureFailures, 1) + 1;
        if (!(count & (count - 1)))
            spBCLog(@"SP_BC_FALLBACK texture failed format=%lu view=%d metalReturnedNil=%d count=%llu",
                    (unsigned long)requested, view, texture == nil, count);
        return nil;
    }
    if (infoOf(texture)) return texture;
    SPBCTextureInfo *info = [SPBCTextureInfo new];
    info.requested = requested;
    info.kind = SPBCKindOfPixelFormat(requested);
    insideTexture++;
    info.physicalFormat = texture.pixelFormat;
    insideTexture--;
    info.compact = info.physicalFormat == MTLPixelFormatASTC_4x4_LDR ||
                   info.physicalFormat == MTLPixelFormatASTC_4x4_sRGB;
    if (!view) {
        info.root = YES;
        NSUInteger edge = MAX(texture.width, MAX(texture.height, texture.depth));
        info.dimensionBucket = edge <= 256 ? 0 : edge <= 512 ? 1 : edge <= 1024 ? 2 : edge <= 2048 ? 3 : 4;
        NSUInteger mips = texture.mipmapLevelCount;
        info.mipBucket = mips <= 1 ? 0 : mips <= 4 ? 1 : mips <= 8 ? 2 : mips <= 12 ? 3 : 4;
        SPBCSize base = {texture.width, texture.height, texture.depth};
        info.rgbaBytes = SPBCTextureBytes(info.kind, base, texture.textureType, mips, texture.arrayLength,
                                         texture.sampleCount);
        info.trackedBytes = info.compact ? SPBCASTCTextureBytes(base, texture.textureType, mips, texture.arrayLength)
                                        : info.rgbaBytes;
        info.storageMode = texture.storageMode;
        // Metal's heap metrics already cover heap backing. Views share their parent's allocation.
        info.histogramAllocatedBytes = texture.allocatedSize;
        if (!texture.heap) info.standaloneAllocatedBytes = info.histogramAllocatedBytes;
        MTLTextureUsage usage = texture.usage;
        SPMemoryClass category = {SPMemoryEdgeClass(edge), SPMemoryMipClass(edge, mips),
                                  (unsigned)info.physicalFormat, (unsigned)usage, (unsigned)info.storageMode,
                                  (unsigned)requested};
        info.histogramBin = SPMemoryFind(&spBCTextureHistogram, SPMemoryKey(category));
        SPMemoryCreate(info.histogramBin, info.trackedBytes, info.histogramAllocatedBytes);
        spBCRecordRenderTarget(texture, usage);
        if (spBCEligibility.enabled)
            SPBCEligibilityBegin(&spBCEligibility, &info->eligibility, (unsigned long)requested,
                                 (unsigned long)texture.textureType, texture.width, texture.height,
                                 texture.depth, texture.mipmapLevelCount, texture.arrayLength,
                                 texture.sampleCount);
    }
    @synchronized ([SPBCTextureInfo class]) {
        spBCTextureStats.allocated++;
        spBCTextureStats.rootsCreated += !view;
        if (info.root && info.compact) {
            spBCTextureStats.compactLive++;
            spBCTextureStats.compactTotal++;
            spBCTextureStats.compactAllocatedBytes += info.histogramAllocatedBytes;
            spBCTextureStats.compactRGBABytes += info.rgbaBytes;
        }
        spBCTextureStats.liveBytes += info.trackedBytes;
        spBCTextureStats.peakBytes = MAX(spBCTextureStats.peakBytes, spBCTextureStats.liveBytes);
        spBCTextureStats.dimensionBytes[info.dimensionBucket] += info.trackedBytes;
        spBCTextureStats.mipBytes[info.mipBucket] += info.trackedBytes;
        spBCTextureStats.standaloneAllocatedBytes += info.standaloneAllocatedBytes;
        if (info.physicalFormat <= MTLPixelFormatASTC_4x4_LDR) {
            spBCTextureStats.liveBytesByFormat[info.physicalFormat] += info.trackedBytes;
            spBCTextureStats.standaloneByFormat[info.physicalFormat] += info.standaloneAllocatedBytes;
        }
        if (info.storageMode <= MTLStorageModeMemoryless) {
            spBCTextureStats.liveBytesByStorage[info.storageMode] += info.trackedBytes;
            spBCTextureStats.standaloneByStorage[info.storageMode] += info.standaloneAllocatedBytes;
        }
    }
    // Immutable after publication. Avoid the atomic association getter's
    // autorelease, which could keep the sentinel alive past the texture.
    objc_setAssociatedObject(texture, &infoKey, info, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    object_setClass(texture, cls);
    atomic_fetch_add(&spBCFormats[requested - 130], 1);
    if (spBCVerbose)
        spBCLog(@"SP_BC_FALLBACK texture format=%lu view=%d size=%lux%lux%lu mips=%lu bytes=%zu",
                (unsigned long)requested, view, (unsigned long)texture.width, (unsigned long)texture.height,
                (unsigned long)texture.depth, (unsigned long)texture.mipmapLevelCount, info.trackedBytes);
    return texture;
}

// --- Hooks on classes found at run time ----------------------------------------

// The implementation each hooked class had before us, so classes whose methods
// we replace (devices, heaps, command buffers, blit encoders) chain correctly.
typedef struct { Class cls; SEL selector; IMP original; } Hook;
enum { MaxHooks = 256 };
static Hook hooks[MaxHooks];
static atomic_uint hookCount;
static IMP original(id self, SEL selector) {
    unsigned count = atomic_load(&hookCount);
    for (Class cls = object_getClass(self); cls; cls = class_getSuperclass(cls))
        for (unsigned i = 0; i < count; i++)
            if (hooks[i].cls == cls && hooks[i].selector == selector) return hooks[i].original;
    return NULL;
}
static void hook(Class cls, SEL selector, IMP replacement) {
    Method existing = class_getInstanceMethod(cls, selector);
    if (!existing || method_getImplementation(existing) == replacement) return;
    @synchronized ([SPBCTextureInfo class]) {
        unsigned count = atomic_load(&hookCount);
        for (unsigned i = 0; i < count; i++) if (hooks[i].cls == cls && hooks[i].selector == selector) return;
        Method method = class_getInstanceMethod(cls, selector);
        // A subclass of a class already hooked inherits our replacement: keep it,
        // or its "original" would be ourselves.
        if (!method || method_getImplementation(method) == replacement) return;
        if (count == MaxHooks) {
            static atomic_flag full = ATOMIC_FLAG_INIT;
            if (!atomic_flag_test_and_set(&full))
                spBCLog(@"SP_BC_FALLBACK hook capacity exceeded class=%s selector=%s",
                        class_getName(cls), sel_getName(selector));
            return;
        }
        hooks[count] = (Hook){ cls, selector, method_getImplementation(method) };
        atomic_store(&hookCount, count + 1);
        class_replaceMethod(cls, selector, replacement, method_getTypeEncoding(method));
    }
}

static char spBCActiveKey;

static bool spBCActive(id device) {
    return objc_getAssociatedObject(device, &spBCActiveKey) != nil;
}

static MTLTextureDescriptor *spBCStoredDescriptor(MTLTextureDescriptor *descriptor) {
    MTLPixelFormat format = descriptor.pixelFormat;
    SPBCDescriptor physical = SPBCPhysicalDescriptor((SPBCDescriptor){.format = format});
    if (physical.format == format) return nil;
    // Metal copies the entire descriptor, including fields newer than this shim.
    MTLTextureDescriptor *copy = [descriptor copy];
    copy.pixelFormat = (MTLPixelFormat)physical.format;
    return copy;
}

static MTLSizeAndAlign spBCHeapSize(id device, SEL selector, MTLTextureDescriptor *descriptor,
                                  MTLSizeAndAlign (*real)(id, SEL, MTLTextureDescriptor *),
                                  MTLPixelFormat *physicalFormat) {
    @autoreleasepool {
        bool active = spBCActive(device);
        if (active) atomic_fetch_add(&spBCSizingQueries, 1);
        MTLTextureDescriptor *stored = active ? spBCStoredDescriptor(descriptor) : nil;
        if (physicalFormat) *physicalFormat = (stored ?: descriptor).pixelFormat;
        return real(device, selector, stored ?: descriptor);
    }
}

#if !SP_METAL_DIAG
static MTLSizeAndAlign spBCHeapSizeHook(id device, SEL selector, MTLTextureDescriptor *descriptor) {
    return spBCHeapSize(device, selector, descriptor,
                        (MTLSizeAndAlign (*)(id, SEL, MTLTextureDescriptor *))original(device, selector), NULL);
}

#endif

static _Thread_local unsigned spBCCreating;
static id newTexture(id owner, SEL selector, MTLTextureDescriptor *descriptor) RETAINED;
static id newTexture(id owner, SEL selector, MTLTextureDescriptor *descriptor) {
    CreateWith real = (CreateWith)original(owner, selector);
    if (!SPBCKindOfPixelFormat(descriptor.pixelFormat)) {
        id texture = real(owner, selector, descriptor);
        if (!spBCCreating) {
            spBCTrackRenderTarget(texture, descriptor.usage);
            if (spBCActive(owner) || (texture && spBCActive([texture device]))) {
                spBCTrackNativeTexture(texture, descriptor.usage);
                spBCRecordRenderTarget(texture, descriptor.usage);
            }
        }
        return texture;
    }
    if (spBCCreating && !spA16Profile()) return real(owner, selector, descriptor);
    // This selector is shared by MTLDevice and MTLHeap.
    bool deviceFactory = spBCActive(owner);
    if (!deviceFactory && !([owner respondsToSelector:@selector(device)] &&
                            spBCActive([(id<MTLHeap>)owner device])))
        return real(owner, selector, descriptor);
    @autoreleasepool {
        MTLTextureDescriptor *stored = spBCStoredDescriptor(descriptor);
        // Only the device factory can select ASTC. Heap allocation and the
        // device's heap sizing query must continue to agree on RGBA8.
        bool standalone = deviceFactory && !spBCCreating;
        if (spBCCompactActive(owner) &&
            SPBC1CompactEligible(descriptor.pixelFormat, descriptor.textureType, descriptor.usage,
                                 descriptor.storageMode, standalone, true))
            stored.pixelFormat = spBCCompactFormat(descriptor.pixelFormat);
        spBCCreating++;
        id texture = real(owner, selector, stored);
        spBCCreating--;
        return converted(texture, descriptor.pixelFormat, false);
    }
}

static id newTextureAtOffset(id<MTLHeap> heap, SEL selector, MTLTextureDescriptor *descriptor,
                             NSUInteger offset) RETAINED;
static id newTextureAtOffset(id<MTLHeap> heap, SEL selector, MTLTextureDescriptor *descriptor, NSUInteger offset) {
    CreateAtOffset real = (CreateAtOffset)original(heap, selector);
    if ((spBCCreating && !spA16Profile()) || !SPBCKindOfPixelFormat(descriptor.pixelFormat) || !spBCActive(heap.device)) {
        id texture = real(heap, selector, descriptor, offset);
        if (!spBCCreating) {
            spBCTrackRenderTarget(texture, descriptor.usage);
            if (spBCActive(heap.device)) spBCRecordRenderTarget(texture, descriptor.usage);
        }
        return texture;
    }
    @autoreleasepool {
        MTLTextureDescriptor *stored = spBCStoredDescriptor(descriptor);
        spBCCreating++;
        id texture = real(heap, selector, stored, offset);
        spBCCreating--;
        return converted(texture, descriptor.pixelFormat, false);
    }
}

static id spBCSurfaceTexture(id device, SEL selector, MTLTextureDescriptor *descriptor,
                             IOSurfaceRef surface, NSUInteger plane) RETAINED;
static id spBCSurfaceTexture(id device, SEL selector, MTLTextureDescriptor *descriptor,
                             IOSurfaceRef surface, NSUInteger plane) {
    if (SPBCKindOfPixelFormat(descriptor.pixelFormat) && spBCActive(device)) {
        spBCReject(SPBCSurface, selector, descriptor.pixelFormat, "IOSurface layout cannot be transcoded");
        return nil;
    }
    id texture = ((SPBCSurfaceFactory)original(device, selector))(device, selector, descriptor, surface, plane);
    if (spBCActive(device)) spBCRecordRenderTarget(texture, descriptor.usage);
    return texture;
}

static NSUInteger spBCLinearAlignment(id device, SEL selector, MTLPixelFormat format) {
    NSUInteger (*real)(id, SEL, MTLPixelFormat) = (void *)original(device, selector);
    unsigned long decoded = SPBCDecodedPixelFormat(format);
    return real(device, selector, decoded && spBCActive(device) ? (MTLPixelFormat)decoded : format);
}

static id spBCBufferTexture(id<MTLBuffer> buffer, SEL selector, MTLTextureDescriptor *descriptor,
                            NSUInteger offset, NSUInteger row) RETAINED;
static id spBCBufferTexture(id<MTLBuffer> buffer, SEL selector, MTLTextureDescriptor *descriptor,
                            NSUInteger offset, NSUInteger row) {
    if (SPBCKindOfPixelFormat(descriptor.pixelFormat) && spBCActive(buffer.device)) {
        // The A16 profile records it as a feature the A16 lacks but does not fail it: the A18 samples it natively.
        spBCReject(SPBCBufferTexture, selector, descriptor.pixelFormat,
                   spA16Profile() ? "unavailable-on-A16: BC buffer alias passed to native BC"
                                  : "pass original BC alias to Metal validation");
    }
    // Linear textures must alias the caller's bytes. A physical descriptor
    // would silently reinterpret those bytes even when the physical pitch fits.
    id texture = ((SPBCBufferTextureFactory)original(buffer, selector))(buffer, selector, descriptor, offset, row);
    if (spBCActive(buffer.device)) spBCRecordRenderTarget(texture, descriptor.usage);
    return texture;
}

static _Thread_local unsigned spBCMakingBuffer;

static id spBCHookBuffer(id<MTLBuffer> buffer, bool noCopy) {
    if (buffer) {
        hook(object_getClass(buffer), @selector(newTextureWithDescriptor:offset:bytesPerRow:), (IMP)spBCBufferTexture);
        if (!spBCMakingBuffer && !spBCMakingStaging && !buffer.heap && spBCActive(buffer.device))
            spBCTrackResource(buffer, noCopy ? &spBCResources.noCopyBuffers : &spBCResources.buffers,
                              noCopy ? buffer.length : buffer.allocatedSize, SPBCUsageCount);
    }
    return buffer;
}

typedef id (*SPBCNewBuffer)(id, SEL, NSUInteger, MTLResourceOptions) RETAINED;
typedef id (*SPBCNewBufferAt)(id, SEL, NSUInteger, MTLResourceOptions, NSUInteger) RETAINED;
typedef id (*SPBCNewBufferBytes)(id, SEL, const void *, NSUInteger, MTLResourceOptions) RETAINED;
typedef id (*SPBCNewBufferNoCopy)(id, SEL, void *, NSUInteger, MTLResourceOptions, void (^)(void *, NSUInteger)) RETAINED;

static id spBCNewBuffer(id owner, SEL selector, NSUInteger length, MTLResourceOptions options) RETAINED;
static id spBCNewBuffer(id owner, SEL selector, NSUInteger length, MTLResourceOptions options) {
    spBCMakingBuffer++;
    id buffer = ((SPBCNewBuffer)original(owner, selector))(owner, selector, length, options);
    spBCMakingBuffer--;
    return spBCHookBuffer(buffer, false);
}
static id spBCNewBufferAt(id owner, SEL selector, NSUInteger length, MTLResourceOptions options, NSUInteger offset) RETAINED;
static id spBCNewBufferAt(id owner, SEL selector, NSUInteger length, MTLResourceOptions options, NSUInteger offset) {
    spBCMakingBuffer++;
    id buffer = ((SPBCNewBufferAt)original(owner, selector))(owner, selector, length, options, offset);
    spBCMakingBuffer--;
    return spBCHookBuffer(buffer, false);
}
static id spBCNewBufferBytes(id owner, SEL selector, const void *bytes, NSUInteger length, MTLResourceOptions options) RETAINED;
static id spBCNewBufferBytes(id owner, SEL selector, const void *bytes, NSUInteger length, MTLResourceOptions options) {
    spBCMakingBuffer++;
    id buffer = ((SPBCNewBufferBytes)original(owner, selector))(owner, selector, bytes, length, options);
    spBCMakingBuffer--;
    return spBCHookBuffer(buffer, false);
}
static id spBCNewBufferNoCopy(id owner, SEL selector, void *bytes, NSUInteger length, MTLResourceOptions options,
                              void (^deallocator)(void *, NSUInteger)) RETAINED;
static id spBCNewBufferNoCopy(id owner, SEL selector, void *bytes, NSUInteger length, MTLResourceOptions options,
                              void (^deallocator)(void *, NSUInteger)) {
    spBCMakingBuffer++;
    id buffer = ((SPBCNewBufferNoCopy)original(owner, selector))(owner, selector, bytes, length, options, deallocator);
    spBCMakingBuffer--;
    return spBCHookBuffer(buffer, true);
}

static id newHeap(id device, SEL selector, MTLHeapDescriptor *descriptor) RETAINED;
static id newHeap(id device, SEL selector, MTLHeapDescriptor *descriptor) {
    id heap = ((CreateWith)original(device, selector))(device, selector, descriptor);
    if (heap && spBCActive(device)) {
        @synchronized (spBCHeaps) { [spBCHeaps addObject:heap]; }
        Class cls = object_getClass(heap);
        hook(cls, @selector(newTextureWithDescriptor:), (IMP)newTexture);
        hook(cls, @selector(newTextureWithDescriptor:offset:), (IMP)newTextureAtOffset);
        hook(cls, @selector(newBufferWithLength:options:), (IMP)spBCNewBuffer);
        hook(cls, @selector(newBufferWithLength:options:offset:), (IMP)spBCNewBufferAt);
    }
    return heap;
}

// Count the buffer until Metal releases it too. The reservation separately
// follows the shim upload and governs admission to the soft staging budget.
static char spBCStagingKey;
@interface SPBCStagingInfo : NSObject {
@public
    size_t bytes, allocatedBytes;
}
@end
@implementation SPBCStagingInfo
- (void)dealloc {
    atomic_fetch_sub(&spBCStagingLive, bytes);
    atomic_fetch_sub(&spBCStagingAllocatedLive, allocatedBytes);
}
@end

static void spBCTrackStaging(id<MTLBuffer> buffer) {
    SPBCStagingInfo *info = [SPBCStagingInfo new];
    info->bytes = buffer.length;
    info->allocatedBytes = buffer.allocatedSize;
    if (info->bytes < 64 * 1024) atomic_fetch_add_explicit(&spBCSmallStagingAllocations, 1, memory_order_relaxed);
    if (info->allocatedBytes > info->bytes)
        atomic_fetch_add_explicit(&spBCStagingPadding, info->allocatedBytes - info->bytes, memory_order_relaxed);
    unsigned long long live = atomic_fetch_add(&spBCStagingLive, info->bytes) + info->bytes;
    spBCMax(&spBCStagingPeak, live);
    unsigned long long allocated = atomic_fetch_add(&spBCStagingAllocatedLive, info->allocatedBytes) + info->allocatedBytes;
    spBCMax(&spBCStagingAllocatedPeak, allocated);
    objc_setAssociatedObject(buffer, &spBCStagingKey, info, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

@interface SPBCUploadTile : NSObject {
@public
    id<MTLBuffer> staging;
    SPBCTile tile;
    NSUInteger offset;
}
@end
@implementation SPBCUploadTile @end

@interface SPBCUpload : NSObject {
@public
    id<MTLBuffer> source;
    id<MTLTexture> destination;
    NSMutableArray<SPBCUploadTile *> *tiles;
    SPBCLayout layout;
    SPBCKind kind;
    bool compact;
    SEL uploadSelector;
    SPBCStagingReservation reservation;
    uint64_t encodedAt;
}
- (void)decode;
- (void)releaseStaging;
@end

@implementation SPBCUpload
- (void)decode {
    const uint8_t *bytes = source.contents;
    for (SPBCUploadTile *part in tiles) {
        if (!spBCConvertTile(kind, compact, bytes, layout, part->tile, (uint8_t *)part->staging.contents + part->offset)) {
            spBCDropLayout(uploadSelector);
            break;
        }
    }
    source = nil;  // The GPU reads staging; the source is only needed through commit.
}
- (void)releaseStaging {
    // Release the shim's Metal references before publishing reusable capacity,
    // even if Metal still retains the command buffer or its resources.
    [tiles removeAllObjects];
    destination = nil;
    NSCondition *condition = spBCStagingCondition();
    [condition lock];
    if (reservation.phase != SPBCStagingReleased) {
        SPBCStagingRelease(&spBCStaging, &reservation);
        [condition broadcast];
    }
    [condition unlock];
}
- (void)dealloc { [self releaseStaging]; }
@end

static id<MTLBuffer> spBCNewStagingBuffer(id<MTLDevice> device, size_t bytes) {
    spBCMakingStaging++;
    id<MTLBuffer> buffer = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    spBCMakingStaging--;
    return buffer;
}

static id<MTLBuffer> spBCAllocateStaging(id<MTLDevice> device, size_t bytes, NSDate *deadline) {
    id<MTLBuffer> buffer = spBCNewStagingBuffer(device, bytes);
    if (buffer) return buffer;
    atomic_fetch_add(&spBCMetalAllocationFailures, 1);

    NSCondition *condition = spBCStagingCondition();
    [condition lock];
    bool released = spBCStaging.inFlight.bytes && [condition waitUntilDate:deadline];
    [condition unlock];
    if (released) {
        buffer = spBCNewStagingBuffer(device, bytes);
        if (!buffer) atomic_fetch_add(&spBCMetalAllocationFailures, 1);
    }
    return buffer;
}

static char uploadsKey, ownerKey;
static const void *spBCUploadMarker;
@interface SPBCOwner : NSObject
@property (nonatomic, weak) id<MTLCommandBuffer> commandBuffer;
@end
@implementation SPBCOwner @end

static void hookBlitEncoderClass(Class cls);
static id spBCBindEncoder(id encoder, id<MTLCommandBuffer> commandBuffer) {
    if (encoder && spBCActive(commandBuffer.device)) {
        hookBlitEncoderClass(object_getClass(encoder));
        SPBCOwner *owner = [SPBCOwner new];
        owner.commandBuffer = commandBuffer;
        objc_setAssociatedObject(encoder, &ownerKey, owner, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    }
    return encoder;
}
static id blitEncoder(id commandBuffer, SEL selector) {
    return spBCBindEncoder(((id (*)(id, SEL))original(commandBuffer, selector))(commandBuffer, selector), commandBuffer);
}
static id blitEncoderWithDescriptor(id commandBuffer, SEL selector, id descriptor) {
    return spBCBindEncoder(((id (*)(id, SEL, id))original(commandBuffer, selector))(commandBuffer, selector, descriptor),
                           commandBuffer);
}
static void commitCommandBuffer(id<MTLCommandBuffer> commandBuffer, SEL selector) {
    NSArray<SPBCUpload *> *pending;
    @synchronized (commandBuffer) {
        pending = objc_getAssociatedObject(commandBuffer, &uploadsKey);
        if (pending) objc_setAssociatedObject(commandBuffer, &uploadsKey, nil, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    }
    unsigned long long batchBytes = 0;
    if (pending.count) {
        atomic_fetch_add(&spBCUploadBatchCount, 1);
        spBCMax(&spBCUploadBatchMax, pending.count);
        spBCMax(&spBCUploadBatchAgeMax, mach_absolute_time() - pending.firstObject->encodedAt);
        objc_setAssociatedObject(commandBuffer, spBCUploadMarker, @YES, OBJC_ASSOCIATION_RETAIN);
        for (SPBCUpload *upload in pending) {
            batchBytes += upload->reservation.bytes;
            [upload decode];
        }
        __block NSArray<SPBCUpload *> *retained = pending;
        [commandBuffer addCompletedHandler:^(id<MTLCommandBuffer> done) {
            (void)done;
            for (SPBCUpload *upload in retained) [upload releaseStaging];
            retained = nil;
        }];
    }
    ((void (*)(id, SEL))original(commandBuffer, selector))(commandBuffer, selector);
    if (pending.count) {
        // Publish eligibility to wait only after the real commit has returned.
        // Completion may already have released some or all reservations.
        NSCondition *condition = spBCStagingCondition();
        [condition lock];
        SPBCStagingRecordBatch(&spBCStaging, batchBytes, pending.count);
        for (SPBCUpload *upload in pending) SPBCStagingSubmit(&spBCStaging, &upload->reservation);
        [condition unlock];
    }
}

typedef void (*BufferToTexture)(id, SEL, id, NSUInteger, NSUInteger, NSUInteger, MTLSize, id, NSUInteger, NSUInteger, MTLOrigin);
typedef void (*BufferToTextureOptions)(id, SEL, id, NSUInteger, NSUInteger, NSUInteger, MTLSize, id,
                                       NSUInteger, NSUInteger, MTLOrigin, MTLBlitOption);

static void stageUpload(id encoder, SEL selector, id<MTLBuffer> source, NSUInteger offset, NSUInteger row,
                        NSUInteger image, MTLSize size, id<MTLTexture> texture, NSUInteger slice, NSUInteger level,
                        MTLOrigin origin, MTLBlitOption options, bool withOptions, SPBCTextureInfo *info) {
    if (source.storageMode == MTLStorageModePrivate || !source.contents) {
        spBCRejectTexture(info, withOptions ? SPBCPrivateSourceOptions : SPBCPrivateSource, selector, info.requested,
                          "source buffer is not CPU visible");
        spBCDrop(selector, "source buffer is not CPU visible");
        return;
    }
    SPBCOwner *owner = objc_getAssociatedObject(encoder, &ownerKey);
    id<MTLCommandBuffer> commandBuffer = owner.commandBuffer;
    SPBCUnsupported operation = withOptions ? SPBCBufferCopyOptions : SPBCBufferCopy;
    if (!commandBuffer || options) {
        const char *reason = commandBuffer ? "unsupported blit options" : "missing command buffer";
        spBCRejectTexture(info, operation, selector, info.requested, reason);
        spBCDrop(selector, reason);
        return;
    }
    SPBCSize mip;
    SPBCLayout layout;
    if (!spBCRegion(texture, level, slice, &mip) ||
        !SPBCMakeLayout(info.kind, mip, spBCOrigin(origin), spBCSize(size), offset, row, image, &layout) ||
        layout.end > source.length) {
        spBCRejectTexture(info, operation, selector, info.requested, "invalid region, pitch, or source range");
        spBCDropLayout(selector);
        return;
    }

    // Reserve once for the whole copy. Waiting between tiles would keep this
    // uncommitted copy's allocations live and repeat the stall for each tile.
    // Buffer-to-texture blits require whole texels or blocks. The stricter
    // alignment for buffer-backed texture views does not apply to these copies.
    size_t alignment = SPBCTexelBytes(info.kind);
    size_t bytes = 0, tileCount = 0;
    SPBCOrigin cursor = {0};
    SPBCTile tile;
    while (spBCNextUploadTile(info.kind, info.compact, layout.size, alignment, &cursor, &tile)) {
        if (tile.bytes > SIZE_MAX - bytes) {
            spBCDropLayout(selector);
            return;
        }
        bytes += tile.bytes;
        tileCount++;
    }
    if (!bytes) {
        spBCDropLayout(selector);
        return;
    }

    SPBCUpload *upload = [SPBCUpload new];
    upload->source = source;
    // Metal owns encoded resources on retained command buffers. Keep the
    // fallback's own reference only where Metal leaves lifetime to the caller.
    if (!commandBuffer.retainedReferences) upload->destination = texture;
    upload->layout = layout;
    upload->kind = info.kind;
    upload->compact = info.compact;
    upload->uploadSelector = selector;
    upload->tiles = [NSMutableArray new];
    NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:0.002];
    spBCReserve(&upload->reservation, bytes, deadline);

    // Allocate all tiles for this copy before encoding it. Once a blit is
    // encoded it cannot be rolled back if a later tile fails to allocate.
    // Small volume copies may contain many sub-page tiles. Keep one buffer
    // for their contiguous, whole-texel ranges. Larger copies retain bounded
    // individual allocations, and a failed packing attempt uses that path too.
    id<MTLBuffer> packed = nil;
    if (SPBCStagingPackTiles(bytes, tileCount, SPBCTileLimit)) {
        packed = spBCNewStagingBuffer(texture.device, bytes);
        if (packed) spBCTrackStaging(packed);
    }
    size_t offsetInBuffer = 0;
    cursor = (SPBCOrigin){0};
    while (spBCNextUploadTile(info.kind, info.compact, layout.size, alignment, &cursor, &tile)) {
        SPBCUploadTile *part = [SPBCUploadTile new];
        part->tile = tile;
        part->staging = packed ?: spBCAllocateStaging(texture.device, tile.bytes, deadline);
        if (packed) {
            part->offset = offsetInBuffer;
            offsetInBuffer += tile.bytes;
        }
        if (!part->staging) {
            [upload releaseStaging];
            spBCDrop(selector, "Metal staging allocation failed");
            return;
        }
        if (!packed) spBCTrackStaging(part->staging);
        [upload->tiles addObject:part];
    }
    upload->encodedAt = mach_absolute_time();
    @synchronized (commandBuffer) {
        NSMutableArray *pending = objc_getAssociatedObject(commandBuffer, &uploadsKey);
        if (!pending) {
            pending = [NSMutableArray new];
            objc_setAssociatedObject(commandBuffer, &uploadsKey, pending, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        }
        [pending addObject:upload];
    }
    IMP real = original(encoder, selector);
    bool volume = texture.textureType == MTLTextureType3D;
    insideTexture++;
    for (SPBCUploadTile *part in upload->tiles) {
        MTLRegion region = spBCPart(origin, part->tile);
        NSUInteger imageBytes = volume ? part->tile.bytes : 0;
        if (withOptions)
            ((BufferToTextureOptions)real)(encoder, selector, part->staging, part->offset, part->tile.row, imageBytes,
                                           region.size, texture, slice, level, region.origin, options);
        else
            ((BufferToTexture)real)(encoder, selector, part->staging, part->offset, part->tile.row, imageBytes,
                                    region.size, texture, slice, level, region.origin);
    }
    insideTexture--;
}

static void copyBufferToTexture(id encoder, SEL selector, id<MTLBuffer> source, NSUInteger offset, NSUInteger row,
                                NSUInteger image, MTLSize size, id<MTLTexture> texture, NSUInteger slice,
                                NSUInteger level, MTLOrigin origin) {
    SPBCTextureInfo *info = insideTexture ? nil : infoOf(texture);
    if (info) {
        @autoreleasepool {
            stageUpload(encoder, selector, source, offset, row, image, size, texture, slice, level, origin, 0, false, info);
        }
    } else ((BufferToTexture)original(encoder, selector))(encoder, selector, source, offset, row, image, size,
                                                         texture, slice, level, origin);
}
static void copyBufferToTextureOptions(id encoder, SEL selector, id<MTLBuffer> source, NSUInteger offset, NSUInteger row,
                                       NSUInteger image, MTLSize size, id<MTLTexture> texture, NSUInteger slice,
                                       NSUInteger level, MTLOrigin origin, MTLBlitOption options) {
    SPBCTextureInfo *info = insideTexture ? nil : infoOf(texture);
    if (info) {
        @autoreleasepool {
            stageUpload(encoder, selector, source, offset, row, image, size, texture, slice, level, origin, options, true, info);
        }
    } else ((BufferToTextureOptions)original(encoder, selector))(encoder, selector, source, offset, row, image, size,
                                                                texture, slice, level, origin, options);
}

static bool spBCCopyAllowed(SPBCTextureInfo *source, SPBCTextureInfo *destination, SEL selector, SPBCUnsupported operation) {
    if ((!source && !destination) ||
        (source && destination && source.physicalFormat == destination.physicalFormat)) return true;
    SPBCTextureInfo *info = source.compact ? source : (destination ?: source);
    spBCRejectTexture(info, operation, selector, info.requested, "copy requires matching physical BC textures");
    return false;
}

static bool spBCCopyLayout(id<MTLTexture> texture, NSUInteger slice, NSUInteger level, MTLOrigin origin,
                           MTLSize size, SPBCKind kind, SPBCLayout *layout) {
    SPBCSize mip;
    if (!spBCRegion(texture, level, slice, &mip)) return false;
    size_t row = SPBCBlockCount(MIN(size.width, mip.width)) * SPBCBlockBytes(kind);
    size_t image = row * SPBCBlockCount(MIN(size.height, mip.height));
    return SPBCMakeLayout(kind, mip, spBCOrigin(origin), spBCSize(size), 0, row, image, layout);
}

static bool spBCSameSize(SPBCSize a, SPBCSize b) {
    return a.width == b.width && a.height == b.height && a.depth == b.depth;
}

static void copyTextureRegion(id encoder, SEL selector, id<MTLTexture> source, NSUInteger sourceSlice, NSUInteger sourceLevel,
                              MTLOrigin sourceOrigin, MTLSize size, id<MTLTexture> destination, NSUInteger destinationSlice,
                              NSUInteger destinationLevel, MTLOrigin destinationOrigin) {
    SPBCTextureInfo *from = insideTexture ? nil : infoOf(source), *to = insideTexture ? nil : infoOf(destination);
    if (!spBCCopyAllowed(from, to, selector, SPBCTextureRegion)) return;
    if (from) {
        SPBCLayout input, output;
        if (!spBCCopyLayout(source, sourceSlice, sourceLevel, sourceOrigin, size, from.kind, &input) ||
            !spBCCopyLayout(destination, destinationSlice, destinationLevel, destinationOrigin, size, to.kind, &output) ||
            !spBCSameSize(input.size, output.size)) {
            spBCRejectTexture(from, SPBCTextureRegion, selector, from.requested, "incompatible region or mip edges");
            return;
        }
        size = MTLSizeMake(input.size.width, input.size.height, input.size.depth);
    }
    insideTexture++;
    ((void (*)(id, SEL, id, NSUInteger, NSUInteger, MTLOrigin, MTLSize, id, NSUInteger, NSUInteger, MTLOrigin))
        original(encoder, selector))(encoder, selector, source, sourceSlice, sourceLevel, sourceOrigin,
                                      size, destination, destinationSlice, destinationLevel, destinationOrigin);
    insideTexture--;
}
static bool spBCCopyRangeFits(id<MTLTexture> texture, NSUInteger slice, NSUInteger level,
                              NSUInteger slices, NSUInteger levels, SPBCSize *mip) {
    return slices && levels && slices - 1 <= NSUIntegerMax - slice &&
           SPBCValidSlice(texture.textureType, texture.arrayLength, slice + (slices - 1)) &&
           spBCRegion(texture, level, slice, mip) && levels <= texture.mipmapLevelCount - level;
}

static void copyTextureLevels(id encoder, SEL selector, id<MTLTexture> source, NSUInteger sourceSlice,
                              NSUInteger sourceLevel, id<MTLTexture> destination, NSUInteger destinationSlice,
                              NSUInteger destinationLevel, NSUInteger sliceCount, NSUInteger levelCount) {
    SPBCTextureInfo *from = insideTexture ? nil : infoOf(source), *to = insideTexture ? nil : infoOf(destination);
    if (!spBCCopyAllowed(from, to, selector, SPBCTextureLevels)) return;
    if (from.compact) {
        SPBCSize input, output;
        if (!spBCCopyRangeFits(source, sourceSlice, sourceLevel, sliceCount, levelCount, &input) ||
            !spBCCopyRangeFits(destination, destinationSlice, destinationLevel, sliceCount, levelCount, &output) ||
            !spBCSameSize(input, output)) {
            spBCRejectTexture(from, SPBCTextureLevels, selector, from.requested, "incompatible slice or mip range");
            return;
        }
    }
    insideTexture++;
    ((void (*)(id, SEL, id, NSUInteger, NSUInteger, id, NSUInteger, NSUInteger, NSUInteger, NSUInteger))original(encoder, selector))
        (encoder, selector, source, sourceSlice, sourceLevel, destination, destinationSlice, destinationLevel, sliceCount, levelCount);
    insideTexture--;
}
static bool spBCHasMipSize(id<MTLTexture> texture, NSUInteger level, SPBCSize base, SPBCSize wanted) {
    for (; level < texture.mipmapLevelCount; level++)
        if (spBCSameSize(SPBCMipSize(base, level), wanted)) return true;
    return false;
}

static void copyTexture(id encoder, SEL selector, id<MTLTexture> source, id<MTLTexture> destination) {
    SPBCTextureInfo *from = insideTexture ? nil : infoOf(source), *to = insideTexture ? nil : infoOf(destination);
    if (!spBCCopyAllowed(from, to, selector, SPBCTextureCopy)) return;
    if (from.compact) {
        SPBCSize input = {source.width, source.height, source.depth};
        SPBCSize output = {destination.width, destination.height, destination.depth};
        if (!spBCHasMipSize(source, 0, input, output) && !spBCHasMipSize(destination, 1, output, input)) {
            spBCRejectTexture(from, SPBCTextureCopy, selector, from.requested, "no matching mip dimensions");
            return;
        }
    }
    insideTexture++;
    ((void (*)(id, SEL, id, id))original(encoder, selector))(encoder, selector, source, destination);
    insideTexture--;
}

static void copyTextureToBuffer(id encoder, SEL selector, id source, NSUInteger slice, NSUInteger level, MTLOrigin origin,
                                MTLSize size, id buffer, NSUInteger offset, NSUInteger row, NSUInteger image) {
    SPBCTextureInfo *info = insideTexture ? nil : infoOf(source);
    if (info) { spBCRejectTexture(info, SPBCReadBlit, selector, info.requested, "BC readback needs an encoder"); return; }
    ((void (*)(id, SEL, id, NSUInteger, NSUInteger, MTLOrigin, MTLSize, id, NSUInteger, NSUInteger, NSUInteger))original(encoder, selector))
        (encoder, selector, source, slice, level, origin, size, buffer, offset, row, image);
}
static void copyTextureToBufferOptions(id encoder, SEL selector, id source, NSUInteger slice, NSUInteger level, MTLOrigin origin,
                                       MTLSize size, id buffer, NSUInteger offset, NSUInteger row, NSUInteger image, MTLBlitOption options) {
    SPBCTextureInfo *info = insideTexture ? nil : infoOf(source);
    if (info) { spBCRejectTexture(info, SPBCReadBlitOptions, selector, info.requested, "BC readback needs an encoder"); return; }
    ((void (*)(id, SEL, id, NSUInteger, NSUInteger, MTLOrigin, MTLSize, id, NSUInteger, NSUInteger, NSUInteger, MTLBlitOption))
        original(encoder, selector))(encoder, selector, source, slice, level, origin, size, buffer, offset, row, image, options);
}

static void spBCGenerateMipmaps(id encoder, SEL selector, id<MTLTexture> texture) {
    SPBCTextureInfo *info = infoOf(texture);
    MTLPixelFormat format = info ? info.requested : texture.pixelFormat;
    if (!insideTexture && SPBCKindOfPixelFormat(format)) {
        if (atomic_fetch_add(&spBCMipgenCount, 1) == 0)
            spBCLog(@"SP_BC_FALLBACK mipgenBC format=%lu size=%lux%lux%lu mips=%lu",
                    (unsigned long)format, (unsigned long)texture.width, (unsigned long)texture.height,
                    (unsigned long)texture.depth, (unsigned long)texture.mipmapLevelCount);
        if (info.compact) {
            spBCRejectTexture(info, SPBCMipgen, selector, format, "ASTC cannot generate mipmaps");
            return;
        }
    }
    insideTexture++;
    ((void (*)(id, SEL, id))original(encoder, selector))(encoder, selector, texture);
    insideTexture--;
}

static void hookBlitEncoderClass(Class cls) {
    hook(cls, @selector(copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:), (IMP)copyBufferToTexture);
    hook(cls, @selector(copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:options:), (IMP)copyBufferToTextureOptions);
    hook(cls, @selector(copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:), (IMP)copyTextureRegion);
    hook(cls, @selector(copyFromTexture:sourceSlice:sourceLevel:toTexture:destinationSlice:destinationLevel:sliceCount:levelCount:), (IMP)copyTextureLevels);
    hook(cls, @selector(copyFromTexture:toTexture:), (IMP)copyTexture);
    hook(cls, @selector(copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:destinationBytesPerRow:destinationBytesPerImage:), (IMP)copyTextureToBuffer);
    hook(cls, @selector(copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:destinationBytesPerRow:destinationBytesPerImage:options:), (IMP)copyTextureToBufferOptions);
    hook(cls, @selector(generateMipmapsForTexture:), (IMP)spBCGenerateMipmaps);
}

static id spBCHookCommandBuffer(id<MTLCommandBuffer> buffer, id<MTLCommandQueue> queue) {
    if (buffer && spBCActive(queue.device)) {
        Class cls = object_getClass(buffer);
        hook(cls, @selector(blitCommandEncoder), (IMP)blitEncoder);
        hook(cls, @selector(blitCommandEncoderWithDescriptor:), (IMP)blitEncoderWithDescriptor);
        hook(cls, @selector(commit), (IMP)commitCommandBuffer);
    }
    return buffer;
}

static id spBCCommandBuffer(id queue, SEL selector) {
    return spBCHookCommandBuffer(((id (*)(id, SEL))original(queue, selector))(queue, selector), queue);
}
static id spBCCommandBufferDescriptor(id queue, SEL selector, id descriptor) {
    return spBCHookCommandBuffer(((id (*)(id, SEL, id))original(queue, selector))(queue, selector, descriptor), queue);
}
static id spBCHookQueue(id queue, id device) {
    if (queue && spBCActive(device)) {
        Class cls = object_getClass(queue);
        hook(cls, @selector(commandBuffer), (IMP)spBCCommandBuffer);
        hook(cls, @selector(commandBufferWithUnretainedReferences), (IMP)spBCCommandBuffer);
        hook(cls, @selector(commandBufferWithDescriptor:), (IMP)spBCCommandBufferDescriptor);
    }
    return queue;
}
typedef id (*SPBCNewQueue)(id, SEL) RETAINED;
typedef id (*SPBCNewQueueCount)(id, SEL, NSUInteger) RETAINED;
static id spBCNewQueue(id device, SEL selector) RETAINED;
static id spBCNewQueue(id device, SEL selector) {
    return spBCHookQueue(((SPBCNewQueue)original(device, selector))(device, selector), device);
}
static id spBCNewQueueCount(id device, SEL selector, NSUInteger count) RETAINED;
static id spBCNewQueueCount(id device, SEL selector, NSUInteger count) {
    return spBCHookQueue(((SPBCNewQueueCount)original(device, selector))(device, selector, count), device);
}
static id spBCNewQueueDescriptor(id device, SEL selector, id descriptor) RETAINED;
static id spBCNewQueueDescriptor(id device, SEL selector, id descriptor) {
    return spBCHookQueue(((CreateWith)original(device, selector))(device, selector, descriptor), device);
}

static bool spA16GuestCaller(void *returnAddress) {
    static bool (*contains)(uintptr_t);
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        contains = dlsym(RTLD_DEFAULT, "sp_client_contains_pc");
        if (!contains) spBCLog(@"SP_A16_PROFILE caller-range unavailable");
    });
    return contains && contains((uintptr_t)ptrauth_strip(returnAddress, ptrauth_key_return_address));
}

static os_unfair_lock spBCMemoryQueryLock = OS_UNFAIR_LOCK_INIT;

static uint64_t spBCWorkingSetCap(void) {
    const char *mib = getenv("SP_GPU_WORKING_SET_MIB");
    if (!mib || *mib < '0' || *mib > '9') return 0;
    char *end;
    unsigned long long count = strtoull(mib, &end, 10);
    return !*end && count <= (UINT64_MAX >> 20) ? (uint64_t)count << 20 : 0;
}

static uint64_t spBCMemoryQuery(SPA16MemoryQuery *query, SEL selector, uint64_t value, void *caller) {
    if (!spA16GuestCaller(caller)) return value;
    uint64_t returned = selector == @selector(recommendedMaxWorkingSetSize)
        ? SPMemoryWorkingSet(value, spBCWorkingSetCap()) : value;
    os_unfair_lock_lock(&spBCMemoryQueryLock);
    bool changed = spA16RecordMemoryQuery(query, value);
    uint64_t count = query->count;
    os_unfair_lock_unlock(&spBCMemoryQueryLock);
    if (changed)
        spBCLog(@"SP_MEM_QUERY sel=%s real=%llu returned=%llu count=%llu", sel_getName(selector),
                (unsigned long long)value, (unsigned long long)returned, (unsigned long long)count);
    return returned;
}

#define SP_BC_MEMORY_QUERY(name, type) \
    static type spBCQuery_##name(id self, SEL selector) { \
        static SPA16MemoryQuery query; \
        type value = ((type (*)(id, SEL))original(self, selector))(self, selector); \
        int savedErrno = errno; \
        value = (type)spBCMemoryQuery(&query, selector, value, __builtin_return_address(0)); \
        errno = savedErrno; \
        return value; \
    }
SP_BC_MEMORY_QUERY(recommendedMaxWorkingSetSize, NSUInteger)
SP_BC_MEMORY_QUERY(currentAllocatedSize, NSUInteger)
SP_BC_MEMORY_QUERY(hasUnifiedMemory, BOOL)
SP_BC_MEMORY_QUERY(maxBufferLength, NSUInteger)
SP_BC_MEMORY_QUERY(physicalMemory, unsigned long long)
#undef SP_BC_MEMORY_QUERY

static void spBCInstallPhysicalMemoryQuery(void) {
    hook(object_getClass(NSProcessInfo.processInfo), @selector(physicalMemory), (IMP)spBCQuery_physicalMemory);
}

static void spBCInstallMemoryQueries(Class cls) {
    hook(cls, @selector(recommendedMaxWorkingSetSize), (IMP)spBCQuery_recommendedMaxWorkingSetSize);
    hook(cls, @selector(currentAllocatedSize), (IMP)spBCQuery_currentAllocatedSize);
    hook(cls, @selector(hasUnifiedMemory), (IMP)spBCQuery_hasUnifiedMemory);
    hook(cls, @selector(maxBufferLength), (IMP)spBCQuery_maxBufferLength);
    spBCInstallPhysicalMemoryQuery();
}

// The launcher calls this at preflight when the cap is enabled, including on
// native BC devices that skip the fallback install.
__attribute__((visibility("default"))) void sp_install_metal_memory_queries(id<MTLDevice> device) {
    if (!spNativeHardwareProfile()) spBCInstallMemoryQueries(object_getClass(device));
}

// Foundation may be queried before the guest requests its Metal device.
__attribute__((constructor)) static void spBCEarlyMemoryQuery(void) {
    // The launcher publishes the session profile before loading this shim.
    if (spNativeHardwareProfile()) return;
    const char *profile = getenv("SP_A16_PROFILE");
    if (profile && strcmp(profile, "1") == 0) {
        @autoreleasepool { spBCInstallPhysicalMemoryQuery(); }
    }
}

// Capability hooks are installed on a concrete class, but only the device
// marked for the guest and direct callers in its __TEXT see simulated values.
static BOOL spA16SupportsBC(id device, SEL selector) {
    BOOL real = ((BOOL (*)(id, SEL))original(device, selector))(device, selector);
    if (!real || !spBCActive(device) || !spA16GuestCaller(__builtin_return_address(0))) return real;
    static atomic_flag logged = ATOMIC_FLAG_INIT;
    if (!atomic_flag_test_and_set(&logged))
        spBCLog(@"SP_A16_PROFILE cap selector=%s real=1 effective=0", sel_getName(selector));
    return spA16EffectiveBC(true, real);
}

static BOOL spA16SupportsFamily(id device, SEL selector, MTLGPUFamily family) {
    BOOL real = ((BOOL (*)(id, SEL, MTLGPUFamily))original(device, selector))(device, selector, family);
    BOOL effective = spA16EffectiveFamily(true, family, real);
    if (effective == real || !spBCActive(device) || !spA16GuestCaller(__builtin_return_address(0))) return real;
    static NSMutableSet<NSNumber *> *loggedFamilies;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ loggedFamilies = [NSMutableSet new]; });
    @synchronized (loggedFamilies) {
        NSNumber *key = @(family);
        if (![loggedFamilies containsObject:key]) {
            [loggedFamilies addObject:key];
            spBCLog(@"SP_A16_PROFILE cap selector=%s family=%lu real=1 effective=0",
                    sel_getName(selector), (unsigned long)family);
        }
    }
    return effective;
}

_Static_assert(MTLGPUFamilyApple9 == 1009 && MTLGPUFamilyMac2 == 2002, "Metal family values changed");

static bool spBCShouldEnable(id<MTLDevice> device) {
    return spA16Profile() || ([device respondsToSelector:@selector(supportsBCTextureCompression)] &&
                              !device.supportsBCTextureCompression);
}

static bool spBCCompactRequested(id<MTLDevice> device) {
    const char *flag = getenv("SP_BC_COMPACT");
    return flag && strcmp(flag, "1") == 0 && [device supportsFamily:MTLGPUFamilyApple2];
}
static void spA16Session(id<MTLDevice> device, bool native) {
    bool profile = !native && spA16Profile();
    char machine[128] = "unknown";
    size_t machineSize = sizeof machine;
    if (sysctlbyname("hw.machine", machine, &machineSize, NULL, 0) != 0)
        snprintf(machine, sizeof machine, "unknown");
    BOOL apple7 = [device supportsFamily:MTLGPUFamilyApple7];
    BOOL apple8 = [device supportsFamily:MTLGPUFamilyApple8];
    BOOL apple9 = [device supportsFamily:MTLGPUFamilyApple9];
    BOOL mac2 = [device supportsFamily:MTLGPUFamilyMac2];
    bool haveBC = [device respondsToSelector:@selector(supportsBCTextureCompression)];
    bool nativeBC = haveBC && device.supportsBCTextureCompression;
    uint64_t footprint = 0;
    bool measured = spA16Footprint(&footprint);
    size_t available = os_proc_available_memory();
    SPHardwareCapabilities caps = {.hasBC = haveBC, .bc = nativeBC,
        .apple2 = [device supportsFamily:MTLGPUFamilyApple2]};
    const char *backend = sp_hw_backend(profile, caps, !native && spBCCompactRequested(device));
#if SP_METAL_DIAG
    // The launcher already wrote the console copy. Keep one record in each log.
    NSString *hardware = [NSString stringWithFormat:
        @"SP_HARDWARE_PROFILE requested=%s effective=%s reason=%s hw.machine=%s GPU=\"%@\" BC=%s "
             @"Apple7=%d Apple8=%d Apple9=%d Mac2=%d textureBackend=%s\n",
            getenv("SP_HW_PROFILE_REQUESTED") ?: "0",
            getenv("SP_HW_PROFILE") ?: (profile || (haveBC && !nativeBC) ? "a16" : "native"),
            getenv("SP_HW_PROFILE_REASON") ?: "legacy-default", machine, device.name, haveBC ? (nativeBC ? "1" : "0") : "n/a",
            apple7, apple8, apple9, mac2, backend];
    sp_metal_diag_record(hardware.UTF8String, false);
#endif
    NSString *line = [NSString stringWithFormat:
        @"SP_A16_PROFILE session build=%s profile=%s textureBackend=%s "
        @"real={hw.machine=%s device=\"%@\" Apple7=%d Apple8=%d Apple9=%d Mac2=%d BC=%s "
        @"phys_footprint=%@ os_proc_available_memory=%zu footprintPlusAvailable=%@ drawable=pending} "
        @"%s={Apple7=%d Apple8=%d Apple9=%d Mac2=%d BC=%s budgetMiB=%s}",
        SP_A16_BUILD_SHA, profile ? "A16" : "native", backend,
        machine, device.name, apple7, apple8, apple9, mac2, haveBC ? (nativeBC ? "1" : "0") : "n/a",
        measured ? @(footprint) : @"n/a", available, measured ? @(footprint + available) : @"n/a",
        profile ? "simulated" : "effective", apple7, apple8,
        spA16EffectiveFamily(profile, MTLGPUFamilyApple9, apple9),
        spA16EffectiveFamily(profile, MTLGPUFamilyMac2, mac2),
        !profile && !haveBC ? "n/a" : spA16EffectiveBC(profile, nativeBC) ? "1" : "0",
        profile ? "4096" : "off"];
    spBCLog(@"%@", line);
    if (!native) objc_setAssociatedObject(device, &spA16SessionDeviceKey, @YES, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    if (profile) spBCLog(@"SP_A16_PROFILE mem%@", spA16BudgetFields(footprint, measured));
}

static void spBCInstall(id<MTLDevice> device, Class cls) {
    bool haveProperty = [device respondsToSelector:@selector(supportsBCTextureCompression)];
    bool enabled = spBCShouldEnable(device);
    spBCLog(@"SP_BC_FALLBACK %s device=%@ reason=%s", enabled ? "enabled" : "disabled", device.name,
            spA16Profile() ? "a16-profile" : enabled ? "no-native-BC" : haveProperty ? "native-BC" : "capability-unavailable");
    hook(cls, @selector(newTextureWithDescriptor:), (IMP)newTexture);
    if (!enabled) return;
    SPBCEligibilityInit(&spBCEligibility);
    const char *elig = getenv("SP_BC_ELIG");
    if (elig && strcmp(elig, "1") == 0) {
        const char *sample = getenv("SP_BC_ELIG_SAMPLE");
        SPBCEligibilityEnable(&spBCEligibility, sample ? (unsigned)atoi(sample) : 16);
    }
    if (spBCCompactRequested(device))
        objc_setAssociatedObject(device, &spBCCompactDeviceKey, @YES, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    spBCInstallMemoryQueries(cls);
    findSharedCache();
    spBCUploadMarker = sel_registerName(SP_BC_UPLOAD_CB_KEY);
    const char *verbose = getenv("SP_BC_VERBOSE");
    spBCVerbose = verbose && strcmp(verbose, "1") == 0;
    spBCHeaps = [[NSHashTable alloc] initWithOptions:NSPointerFunctionsWeakMemory |
                                                    NSPointerFunctionsObjectPointerPersonality capacity:0];
    objc_setAssociatedObject(device, &spBCActiveKey, @YES, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
#if !SP_METAL_DIAG
    hook(cls, @selector(heapTextureSizeAndAlignWithDescriptor:), (IMP)spBCHeapSizeHook);
#endif
    hook(cls, @selector(newTextureWithDescriptor:iosurface:plane:), (IMP)spBCSurfaceTexture);
    hook(cls, @selector(newHeapWithDescriptor:), (IMP)newHeap);
    hook(cls, @selector(minimumLinearTextureAlignmentForPixelFormat:), (IMP)spBCLinearAlignment);
    hook(cls, @selector(newBufferWithLength:options:), (IMP)spBCNewBuffer);
    hook(cls, @selector(newBufferWithBytes:length:options:), (IMP)spBCNewBufferBytes);
    hook(cls, @selector(newBufferWithBytesNoCopy:length:options:deallocator:), (IMP)spBCNewBufferNoCopy);
    hook(cls, @selector(newCommandQueue), (IMP)spBCNewQueue);
    hook(cls, @selector(newCommandQueueWithMaxCommandBufferCount:), (IMP)spBCNewQueueCount);
    hook(cls, sel_registerName("newCommandQueueWithDescriptor:"), (IMP)spBCNewQueueDescriptor);
    if (spA16Profile()) {
        hook(cls, @selector(supportsBCTextureCompression), (IMP)spA16SupportsBC);
        hook(cls, @selector(supportsFamily:), (IMP)spA16SupportsFamily);
    }
    spBCStartMemoryPressure();
    spBCStartSummary(device);
}
