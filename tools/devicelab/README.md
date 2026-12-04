# Device Lab (offline skeleton)

Run `python3 tools/devicelab/devicelab.py identify-mock device.json` to inspect a
synthetic JSON object with `identifier`, `model`, and `ios_version` fields.
Run `python3 tools/devicelab/devicelab.py compare before.json after.json` to
compare top-level fields of two session objects. The comparison records missing
fields separately from fields whose value is null.

Run tests with `python3 -m unittest discover -s tools/devicelab`.
`list-devices` and `identify IDENTIFIER` use the optional pymobiledevice3
async API, imported only when needed; a missing package is reported as unavailable.
The adapter is tested with a simulated API and has not been tested on hardware.
`services IDENTIFIER` probes service access; `collect IDENTIFIER COMMIT SESSION`
creates a new `sessions/IDENTIFIER/COMMIT/SESSION` directory, records a manifest,
streams syslog for five seconds by default, and pulls crash and Jetsam reports
without deleting device reports. `--seconds` changes the duration and `--root`
changes the session root. Collected diagnostics may contain personal data.
Collection and service access are simulated in tests, not validated physically.
Kit installation is not implemented: `apps/companion-a16` is absent in this
checkout, so its command-line contract cannot yet be verified.
USB, JIT, and remote control remain unvalidated on physical hardware.
