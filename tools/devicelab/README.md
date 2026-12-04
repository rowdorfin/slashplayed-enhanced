# Device Lab (offline skeleton)

Run `python3 tools/devicelab/devicelab.py identify-mock device.json` to inspect a
synthetic JSON object with `identifier`, `model`, and `ios_version` fields.
Run `python3 tools/devicelab/devicelab.py compare before.json after.json` to
compare top-level fields of two session objects. The comparison records missing
fields separately from fields whose value is null.

Run tests with `python3 -m unittest discover -s tools/devicelab`.
This skeleton does not connect to a device, install kits, or collect logs.
USB, JIT, and remote control remain unvalidated on physical hardware.
