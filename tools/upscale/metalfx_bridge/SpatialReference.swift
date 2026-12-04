// REFERENCE ONLY: not compiled or integrated. API and formats require Apple validation.
import Metal
import MetalFX

@available(iOS 16.0, macOS 13.0, *)
func makeReferenceScaler(device: MTLDevice, input: MTLTexture, output: MTLTexture) -> MTLFXSpatialScaler? {
    guard MTLFXSpatialScalerDescriptor.supportsDevice(device) else { return nil } // unavailable
    let descriptor = MTLFXSpatialScalerDescriptor()
    descriptor.inputWidth = input.width
    descriptor.inputHeight = input.height
    descriptor.outputWidth = output.width
    descriptor.outputHeight = output.height
    descriptor.colorTextureFormat = input.pixelFormat
    descriptor.outputTextureFormat = output.pixelFormat
    descriptor.colorProcessingMode = .perceptual
    return descriptor.makeSpatialScaler(device: device) // nil means unavailable
}

@available(iOS 16.0, macOS 13.0, *)
func encodeReference(_ scaler: MTLFXSpatialScaler, input: MTLTexture, output: MTLTexture, commandBuffer: MTLCommandBuffer) {
    scaler.colorTexture = input
    scaler.outputTexture = output
    scaler.encode(commandBuffer: commandBuffer)
}
