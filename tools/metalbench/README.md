# Metal benchmark smoke test

On macOS with Xcode, compile with `xcrun swiftc tools/metalbench/main.swift -o /tmp/metalbench`
and run `/tmp/metalbench`. It uploads synthetic RGBA data through a staging buffer,
then compares the texture readback byte for byte. Four resource cycles each hold
32 one-MiB buffers before dropping their references. The JSON reports the count
and peak logical bytes held by this test; it does not measure physical memory or
prove when the driver frees it. This is a smoke test, not a performance result.
BC decoding, ASTC conversion, render-pass execution, and on-device visual validation remain unimplemented.
Metal hardware availability on a CI runner is not assumed.
