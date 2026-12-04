import Foundation
import Metal

// This smoke test uses synthetic data only and is independent of the game.
guard let device = MTLCreateSystemDefaultDevice(), let queue = device.makeCommandQueue() else {
    fputs("Metal device or command queue unavailable\n", stderr)
    exit(1)
}
let width = 64, height = 64, bytesPerRow = width * 4
let descriptor = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba8Unorm,
    width: width, height: height, mipmapped: false)
descriptor.usage = [.shaderRead, .renderTarget]
descriptor.storageMode = .shared
guard let texture = device.makeTexture(descriptor: descriptor),
      let staging = device.makeBuffer(length: bytesPerRow * height, options: .storageModeShared),
      let command = queue.makeCommandBuffer(), let blit = command.makeBlitCommandEncoder() else {
    fputs("Metal resource allocation failed\n", stderr)
    exit(1)
}
let pixels = staging.contents().bindMemory(to: UInt8.self, capacity: bytesPerRow * height)
for index in 0..<(bytesPerRow * height) { pixels[index] = UInt8(index % 251) }
blit.copy(from: staging, sourceOffset: 0, sourceBytesPerRow: bytesPerRow,
          sourceBytesPerImage: bytesPerRow * height, sourceSize: MTLSize(width: width, height: height, depth: 1),
          to: texture, destinationSlice: 0, destinationLevel: 0, destinationOrigin: MTLOrigin(x: 0, y: 0, z: 0))
blit.endEncoding()
command.commit()
command.waitUntilCompleted()
guard command.status == .completed else {
    fputs("Metal upload failed: \(String(describing: command.error))\n", stderr)
    exit(1)
}
var output = [UInt8](repeating: 0, count: bytesPerRow * height)
output.withUnsafeMutableBytes { bytes in
    texture.getBytes(bytes.baseAddress!, bytesPerRow: bytesPerRow,
                     from: MTLRegionMake2D(0, 0, width, height), mipmapLevel: 0)
}
guard output.enumerated().allSatisfy({ $0.element == UInt8($0.offset % 251) }) else {
    fputs("texture readback mismatch\n", stderr)
    exit(1)
}
// Count references held by this test, not physical or driver-resident memory.
let rounds = 4, buffersPerRound = 32, bufferBytes = 1024 * 1024
var created = 0, released = 0, logicalPeak = 0
for _ in 0..<rounds {
    let succeeded: Bool = autoreleasepool {
        var buffers: [MTLBuffer] = []
        for _ in 0..<buffersPerRound {
            guard let buffer = device.makeBuffer(length: bufferBytes, options: .storageModeShared) else {
                return false
            }
            buffers.append(buffer)
            created += 1
            logicalPeak = max(logicalPeak, buffers.count * bufferBytes)
        }
        released += buffers.count
        buffers.removeAll()
        return true
    }
    guard succeeded else {
        fputs("Metal buffer allocation failed during resource cycle\n", stderr)
        exit(1)
    }
}
func testBC1() throws -> String {
    guard device.supportsBCTextureCompression else { return "skipped" }
    let source = """
    #include <metal_stdlib>
    using namespace metal;
    kernel void decode(texture2d<float, access::read> input [[texture(0)]],
                       device float4 *output [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
        if (p.x < 8 && p.y < 4) output[p.y * 8 + p.x] = input.read(p);
    }
    """
    let library = try device.makeLibrary(source: source, options: nil)
    guard let function = library.makeFunction(name: "decode") else { throw NSError(domain: "BC1 function", code: 1) }
    let pipeline = try device.makeComputePipelineState(function: function)
    let desc = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bc1_RGBA, width: 8, height: 4, mipmapped: false)
    desc.storageMode = .shared
    desc.usage = .shaderRead
    guard let compressed = device.makeTexture(descriptor: desc),
          let decoded = device.makeBuffer(length: 32 * 4 * MemoryLayout<Float>.size, options: .storageModeShared),
          let commands = queue.makeCommandBuffer(), let encoder = commands.makeComputeCommandEncoder() else {
        throw NSError(domain: "BC1 allocation", code: 1)
    }
    // Block 0: RGB565 f800=red, 07e0=green; index 1 selects green.
    // Block 1: 0000 < ffff selects three-colour mode; index 3 is transparent black.
    let blocks: [UInt8] = [0x00, 0xf8, 0xe0, 0x07, 0x55, 0x55, 0x55, 0x55,
                           0x00, 0x00, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff]
    blocks.withUnsafeBytes { compressed.replace(region: MTLRegionMake2D(0, 0, 8, 4), mipmapLevel: 0,
                                                 withBytes: $0.baseAddress!, bytesPerRow: 16) }
    encoder.setComputePipelineState(pipeline)
    encoder.setTexture(compressed, index: 0)
    encoder.setBuffer(decoded, offset: 0, index: 0)
    encoder.dispatchThreads(MTLSize(width: 8, height: 4, depth: 1),
                            threadsPerThreadgroup: MTLSize(width: 8, height: 4, depth: 1))
    encoder.endEncoding()
    commands.commit()
    commands.waitUntilCompleted()
    guard commands.status == .completed else { throw NSError(domain: "BC1 command", code: 1) }
    let values = decoded.contents().bindMemory(to: Float.self, capacity: 128)
    for y in 0..<4 {
        for x in 0..<8 {
            let expected: [Float] = x < 4 ? [0, 1, 0, 1] : [0, 0, 0, 0]
            for component in 0..<4 where abs(values[(y * 8 + x) * 4 + component] - expected[component]) > 0.001 {
                throw NSError(domain: "BC1 mismatch", code: 1)
            }
        }
    }
    return "passed"
}
let bc1Status = try testBC1()
func syntheticProfile() throws -> [String: Int] {
    let data = try Data(contentsOf: URL(fileURLWithPath: "tools/metalbench/profiles/ventobravo-2342af8.json"))
    guard let profile = try JSONSerialization.jsonObject(with: data) as? [String: Any],
          let count = profile["textures_created"] as? Int, let frees = profile["texture_frees"] as? Int,
          let stagingBytes = profile["staging_peak_bytes"] as? Int, let seed = profile["seed"] as? Int,
          let sides = profile["synthetic_texture_sides"] as? [Int], !sides.isEmpty,
          count > 0, frees >= 0, frees <= count, stagingBytes > 0,
          sides.allSatisfy({ $0 > 0 && $0 <= 1024 }) else {
        throw NSError(domain: "invalid synthetic profile", code: 1)
    }
    guard let stagingBuffer = device.makeBuffer(length: stagingBytes, options: .storageModeShared) else {
        throw NSError(domain: "synthetic staging allocation", code: 1)
    }
    var state = UInt32(truncatingIfNeeded: seed)
    var textures: [MTLTexture?] = []
    var sizes: [Int] = []
    var liveBytes = 0, peakBytes = stagingBuffer.length, releasedCount = 0
    for index in 0..<count {
        state = state &* 1664525 &+ 1013904223
        let side = sides[Int(state % UInt32(sides.count))]
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba8Unorm, width: side, height: side, mipmapped: false)
        d.storageMode = .private
        guard let texture = device.makeTexture(descriptor: d) else { throw NSError(domain: "synthetic texture allocation", code: 1) }
        let bytes = side * side * 4
        textures.append(texture)
        sizes.append(bytes)
        liveBytes += bytes
        peakBytes = max(peakBytes, liveBytes + stagingBuffer.length)
        // Spread exactly `frees` releases over the sequence, oldest first.
        let target = (index + 1) * frees / count
        if target > releasedCount {
            textures[releasedCount] = nil
            liveBytes -= sizes[releasedCount]
            releasedCount += 1
        }
    }
    return ["textures_created": textures.count, "texture_references_released": releasedCount,
            "textures_live_before_cleanup": textures.count - releasedCount,
            "staging_logical_bytes": stagingBuffer.length, "peak_logical_bytes": peakBytes, "seed": seed]
}
let synthetic = try syntheticProfile()
let result: [String: Any] = ["device": device.name, "test": "staging_upload_readback",
                             "status": "passed", "bytes": output.count,
                             "bc1": bc1Status,
                             "synthetic_allocation_profile": synthetic,
                             "resource_cycle": ["created": created, "references_released": released,
                                                "logical_peak_bytes": logicalPeak]]
let json = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
print(String(decoding: json, as: UTF8.self))
