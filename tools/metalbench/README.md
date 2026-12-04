# Metal benchmark smoke test

| Environment | Coverage | Requirements |
| --- | --- | --- |
| Linux or Windows host: `python tools/hostbench/hostbench.py` | Synthetic reference BC1/BC2/BC3 decoding, CPU copy simulation, and JSON throughput and byte counts. The existing research ASTC chain runs when a compatible C compiler is available; otherwise JSON reports it unavailable. | Python standard library; C compiler for ASTC only. No GPU upload. |
| Apple: `tools/metalbench/main.swift` | Metal upload/readback, resource lifecycle, and native BC1 sampling where supported. | Apple SDK, Swift, and a Metal device. |

These are separate measurements. Host timings do not measure Metal or device performance.

On macOS with Xcode, compile with `xcrun swiftc tools/metalbench/main.swift -o /tmp/metalbench`
and run `/tmp/metalbench`. It uploads synthetic RGBA data through a staging buffer,
then compares the texture readback byte for byte. Four resource cycles each hold
32 one-MiB buffers before dropping their references. The JSON reports the count
and peak logical bytes held by this test; it does not measure physical memory or
prove when the driver frees it. This is a smoke test, not a performance result.
Two native BC1 blocks are sampled by a compute shader and checked against green
and transparent-black vectors; the JSON reports `skipped` if BC is unsupported.
The BC test still requires an Apple CI run. ASTC conversion, render-pass execution,
and on-device visual validation remain unimplemented.

The synthetic Ventobravo profile uses logged aggregate counts and staging peak,
but fixed-seed texture sizes and release order are invented. Its peak is logical
requested bytes, not measured GPU memory. Run from the repository root so the
profile can be found. It does not model device behavior or memory termination.
Metal hardware availability on a CI runner is not assumed.
