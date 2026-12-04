# Host upscaling reference — class C

Run `python3 -m unittest discover -s tools/upscale -v` and
`python3 tools/upscale/upscale.py` (`--json` for machine-readable rows,
`--amount 0.5` sets unsharp strength). Standard library only; Python's default
JSON encoder represents infinite PSNR as `Infinity`. Each of six seeded 32×32
grayscale fixtures is reduced with bilinear sampling and reconstructed at both
scales. This simple reduction has no antialiasing prefilter. RGB PSNR and 8×8
SSIM reuse `research/bc-quality/bcq.py`. Gradient is mean absolute horizontal
adjacent difference; halo is mean absolute error on flat reference pixels two
horizontal pixels from a high-contrast edge (empty sets show `None`). This
diagnostic includes blur and is not a perceptual ringing metric. Timings cover
reconstruction and optional sharpening only; they are CPU host measurements.

On this synthetic HUD nearest had highest PSNR/SSIM at both scales, with sharp
nearest producing exact reconstruction at 0.75 on this particular grid. It also
produces blocky edges; this does not establish general HUD quality. Preserve HUD
at native resolution where possible; do not extrapolate to real graphics.

Theoretical BGRA8 bytes at 2560×1238, rounded input height to nearest integer:

| Scale | Input size | Input bytes | Output bytes | Combined bytes |
| --- | --- | ---: | ---: | ---: |
| 0.5 | 1280×619 | 3,169,280 | 12,677,120 | 15,846,400 |
| 0.75 | 1920×929 | 7,134,720 | 12,677,120 | 19,811,840 |

These counts exclude alignment, duplicate buffers, and scaler internal memory.
`metalfx_bridge/SpatialReference.swift` is an uncompiled reference only. MetalFX
on device should wait for evidence of separate scene and HUD passes and verified
device support; see `research/metalfx/README.md`. No A16 support is claimed.
