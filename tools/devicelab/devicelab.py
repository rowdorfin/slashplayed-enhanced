#!/usr/bin/env python3
"""Offline device lab skeleton; the mock backend does not connect to hardware."""
import argparse
import json
from pathlib import Path


def read_object(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def identify(backend):
    """Return device identity supplied by a backend, including absent fields."""
    info = backend.device_info()
    return {key: info.get(key) for key in ("identifier", "model", "ios_version")}


class MockBackend:
    def __init__(self, info):
        self.info = info

    def device_info(self):
        return self.info


def compare(before, after):
    """Report added, removed, and changed top-level fields without losing nulls."""
    changes = {}
    for key in sorted(before.keys() | after.keys()):
        if key not in before:
            changes[key] = {"kind": "added", "after": after[key]}
        elif key not in after:
            changes[key] = {"kind": "removed", "before": before[key]}
        elif before[key] != after[key]:
            changes[key] = {"kind": "changed", "before": before[key], "after": after[key]}
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    identity = commands.add_parser("identify-mock", help="read mock identity from JSON")
    identity.add_argument("fixture")
    diff = commands.add_parser("compare", help="compare two JSON session objects")
    diff.add_argument("before")
    diff.add_argument("after")
    args = parser.parse_args()
    try:
        if args.command == "identify-mock":
            result = {"backend": "mock", "hardware_validation": "not validated",
                      "device": identify(MockBackend(read_object(args.fixture)))}
        else:
            result = compare(read_object(args.before), read_object(args.after))
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, ValueError) as error:
        parser.exit(2, f"error: {error}\n")


if __name__ == "__main__":
    main()
