# Metal benchmark smoke test

On macOS with Xcode, compile with `xcrun swiftc tools/metalbench/main.swift -o /tmp/metalbench`
and run `/tmp/metalbench`. It uploads synthetic RGBA data through a staging buffer,
then compares the texture readback byte for byte. This is a smoke test, not a
performance result. BC decoding, ASTC conversion, render-pass execution, resource
churn, memory pressure, and on-device visual validation remain unimplemented.
Metal hardware availability on a CI runner is not assumed.
