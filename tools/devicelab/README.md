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
`install-kit --kit PATH` prints the `slashplayed-companion install` command by
default; pass `--execute` to run it. Optional `--udid`, `--apple-id`, and
`--companion` select the device, account, and executable. Passwords are handled
by the Companion, not Device Lab. Installation is not validated physically.
This checkout's Companion has no `logs` command.
USB, JIT, and remote control remain unvalidated on physical hardware.

## Offline import and comparison (class C)

`ingest DIR --root ROOT` copies a directory with `manifest.json` containing
`device`, `commit`, and `session` into a new `ROOT/sessions/device/commit/session`.
It classifies `.ips` by whether the relative path contains `jetsam`, `.log` and
`.txt` as logs, and `metrics.json` as metrics. Unknown files are skipped, source
is preserved, symbolic links are rejected, and an existing session is never
overwritten. Classification is by filename, not content. Inspect unfamiliar
reports manually. Manifest `config` can be a label or an object of presets and
CVars; this tool does not apply settings.

`compare-configs SESSION_A SESSION_B` reports both configs and changed scalar
metrics, with numeric deltas and explicit missing values. It runs the local
`scripts/logan/logan.py --json` on the first sorted log when available, or reads
`metrics.json` (also `metrics/metrics.json`). Lists are omitted; inspect logs
when multiple files exist. Results do not establish causality between configs.

`diagnostic REPORT.ips` accepts one JSON object or Apple's header plus body
objects. It extracts known exception and termination fields, `memoryLimit`
without assuming its units, and Jetsam process `rpages` only when `pageSize`
is present. The maximum reported process footprint is a snapshot, not a peak
over time. Unknown fields and missing values are explicitly marked `campo
desconhecido`; schemas and units require validation against actual reports.
The fixtures in `fixtures/` are synthetic and are not device captures.
USB, JIT, installation, and real collection remain **NÃO validados fisicamente**.
