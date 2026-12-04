#!/usr/bin/env python3
"""Offline device lab skeleton; the mock backend does not connect to hardware."""
import argparse
import asyncio
import json
import subprocess
from pathlib import Path
from adapters import PyMobileDevice3Adapter, UnavailableError
from sessions import collect_session
from offline import compare_configs, diagnostic, ingest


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
    commands.add_parser("list-devices", help="list devices using pymobiledevice3")
    real_identity = commands.add_parser("identify", help="identify a device using pymobiledevice3")
    real_identity.add_argument("identifier")
    services = commands.add_parser("services", help="probe device services")
    services.add_argument("identifier")
    collect = commands.add_parser("collect", help="collect diagnostics into a new session")
    collect.add_argument("identifier")
    collect.add_argument("commit")
    collect.add_argument("session")
    collect.add_argument("--root", default=".")
    collect.add_argument("--seconds", type=int, default=5)
    install = commands.add_parser("install-kit", help="prepare or run Companion installation")
    install.add_argument("--kit", required=True)
    install.add_argument("--udid")
    install.add_argument("--apple-id")
    install.add_argument("--companion", default="slashplayed-companion")
    mode = install.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    diff = commands.add_parser("compare", help="compare two JSON session objects")
    diff.add_argument("before")
    diff.add_argument("after")
    configs = commands.add_parser("compare-configs", help="compare two session configurations and metrics")
    configs.add_argument("before")
    configs.add_argument("after")
    ingest_cmd = commands.add_parser("ingest", help="copy a manifest-bearing directory into a new session")
    ingest_cmd.add_argument("directory")
    ingest_cmd.add_argument("--root", default=".")
    report = commands.add_parser("diagnostic", help="summarize an IPS JSON report")
    report.add_argument("report")
    args = parser.parse_args()
    try:
        if args.command == "identify-mock":
            result = {"backend": "mock", "hardware_validation": "not validated",
                      "device": identify(MockBackend(read_object(args.fixture)))}
        elif args.command == "list-devices":
            result = {"devices": asyncio.run(PyMobileDevice3Adapter().list_devices()),
                      "hardware_validation": "not validated"}
        elif args.command == "identify":
            result = {"device": asyncio.run(PyMobileDevice3Adapter().identify(args.identifier)),
                      "hardware_validation": "not validated"}
        elif args.command == "services":
            result = {"services": asyncio.run(PyMobileDevice3Adapter().check_services(args.identifier)),
                      "hardware_validation": "not validated"}
        elif args.command == "collect":
            path = asyncio.run(collect_session(PyMobileDevice3Adapter(), args.root, args.identifier,
                                               args.commit, args.session, args.seconds))
            result = {"session": str(path), "hardware_validation": "not validated"}
        elif args.command == "install-kit":
            command = [args.companion, "install", "--kit", args.kit]
            for flag, value in (("--udid", args.udid), ("--apple-id", args.apple_id)):
                if value is not None:
                    command.extend([flag, value])
            if args.execute:
                subprocess.run(command, check=True)
            result = {"command": command, "mode": "executed" if args.execute else "dry-run",
                      "hardware_validation": "not validated"}
        elif args.command == "compare-configs":
            result = compare_configs(args.before, args.after)
        elif args.command == "ingest":
            result = ingest(args.directory, args.root)
        elif args.command == "diagnostic":
            result = diagnostic(args.report)
        else:
            result = compare(read_object(args.before), read_object(args.after))
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, UnavailableError) as error:
        parser.exit(2, f"error: {error}\n")


if __name__ == "__main__":
    main()
