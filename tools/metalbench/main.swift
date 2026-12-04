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
let result: [String: Any] = ["device": device.name, "test": "staging_upload_readback",
                             "status": "passed", "bytes": output.count,
                             "resource_cycle": ["created": created, "references_released": released,
                                                "logical_peak_bytes": logicalPeak]]
let json = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
print(String(decoding: json, as: UTF8.self))
