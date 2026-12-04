#!/usr/bin/env python3
"""Offline triage for Slashplayed session logs.

The launcher and the shims write plain-text logs (`spconsole.log`,
`sp-metal-diag.log`). This tool reads those files only: it never opens the
device, changes a setting, or touches the original log. It is standard-library
Python so it runs in WSL and in CI without a virtualenv.

First slice: footprint peak and the malloc series, as text or `--json`. The
parser keeps every recognised line so later checks (callsites, Metal, staging)
reuse the same records instead of re-reading the log.

Missing data stays missing: a sample is only reported when the log contains
it, and a peak comes from a value the log actually printed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

MIB = 1024 * 1024

# A console line is a wall-clock stamp, an optional "[sp:Subsystem]" tag, and a
# free-form message. The Metal diagnostic log repeats some lines without the
# stamp, so the timestamp is optional on purpose.
_LINE_RE = re.compile(r"^(?P<ts>\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+(?P<rest>.*)$")
_SUB_RE = re.compile(r"^\[(?P<sub>[^\]]+)\]\s+(?P<rest>.*)$")
_KV_RE = re.compile(r'(?P<key>[A-Za-z_][A-Za-z0-9_.\-]*)=(?P<value>"(?:[^"\\]|\\.)*"|\S+)')

# "stats: 28.9 fps, worst 230 ms, ... footprint 3280 MB (peak 3304), 815 MB left"
_STATS_RE = re.compile(
    r"stats:\s+(?P<fps>[0-9.]+)\s+fps,\s+worst\s+(?P<worst>\d+)\s+ms,"
    r"\s+(?P<slow>\d+)\s+over\s+50\s+ms.*?"
    r"footprint\s+(?P<footprint>\d+)\s+MB\s+\(peak\s+(?P<peak>\d+)\),\s+"
    r"(?P<left>\d+)\s+MB\s+left",
    re.DOTALL,
)
_WARNING_RE = re.compile(r"lifecycle:\s+MEMORY WARNING")


@dataclass(frozen=True)
class LogRecord:
    """One classified line. `ts` is None for the Metal log's unstamped copies."""

    source: str
    line_no: int
    ts: Optional[float]
    ts_text: Optional[str]
    subsystem: Optional[str]
    tag: str
    message: str
    kv: Dict[str, str]
    raw: str


def parse_clock(ts: str) -> float:
    """Seconds since midnight, keeping fractional seconds when present."""
    hour, minute, rest = ts.split(":")
    return int(hour) * 3600 + int(minute) * 60 + float(rest)


def parse_kv(message: str) -> Dict[str, str]:
    """Collect `key=value` tokens, including quoted values with spaces.

    A value that itself contains `=` (the Metal summary's `formats=130=899,…`)
    is kept whole: the regex consumes the token up to whitespace, then resumes.
    Duplicate keys keep the last occurrence, which matches how the shims print
    one value per key.
    """
    out: Dict[str, str] = {}
    for match in _KV_RE.finditer(message):
        value = match.group("value")
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1].replace('\\"', '"')
        out[match.group("key")] = value
    return out


def classify(rest: str) -> Tuple[Optional[str], str, str]:
    subsystem: Optional[str] = None
    match = _SUB_RE.match(rest)
    if match:
        subsystem = match.group("sub")
        rest = match.group("rest")
    first = rest.split(None, 1)[0] if rest.strip() else ""
    if first.endswith(":"):
        tag = first[:-1]
    elif "=" in first:
        tag = first.split("=", 1)[0]
    else:
        tag = first
    return subsystem, tag, rest


def parse_lines(lines: Iterable[str], source: str = "<memory>") -> List[LogRecord]:
    records: List[LogRecord] = []
    for line_no, raw in enumerate(lines, 1):
        text = raw.rstrip("\r\n")
        if not text.strip():
            continue
        ts: Optional[float] = None
        ts_text: Optional[str] = None
        match = _LINE_RE.match(text)
        if match:
            ts_text = match.group("ts")
            ts = parse_clock(ts_text)
            rest = match.group("rest")
        else:
            rest = text
        subsystem, tag, message = classify(rest)
        records.append(
            LogRecord(
                source=source,
                line_no=line_no,
                ts=ts,
                ts_text=ts_text,
                subsystem=subsystem,
                tag=tag,
                message=message,
                kv=parse_kv(message),
                raw=text,
            )
        )
    return records


def parse_file(path: str) -> List[LogRecord]:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return parse_lines(handle, source=path)


def _int(kv: Dict[str, str], key: str) -> Optional[int]:
    value = kv.get(key)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _first_ts(records: Sequence[LogRecord]) -> Optional[LogRecord]:
    return next((record for record in records if record.ts is not None), None)


def _fmt_mib(value: Optional[int]) -> str:
    if value is None:
        return "n/a"
    return f"{value / MIB:.1f}"


def collect_footprint(records: Sequence[LogRecord]) -> List[Dict[str, object]]:
    """Exact `SP_MEM` samples, or the coarser `stats:` footprint as fallback."""
    points: List[Dict[str, object]] = []
    for record in records:
        if record.tag != "SP_MEM" or record.ts is None:
            continue
        value = _int(record.kv, "phys_footprint")
        if value is None:
            continue
        points.append(
            {
                "ts": record.ts,
                "ts_text": record.ts_text,
                "line": record.line_no,
                "bytes": value,
                "resident": _int(record.kv, "resident_size"),
                "compressed": _int(record.kv, "compressed"),
                "metal_tracked": _int(record.kv, "metalTracked"),
            }
        )
    if points:
        return points
    for record in records:
        if record.tag != "stats" or record.ts is None:
            continue
        match = _STATS_RE.search(record.raw)
        if not match:
            continue
        points.append(
            {
                "ts": record.ts,
                "ts_text": record.ts_text,
                "line": record.line_no,
                "bytes": int(match.group("footprint")) * MIB,
                "resident": None,
                "compressed": None,
                "metal_tracked": None,
                "source": "stats",
            }
        )
    return points


def collect_malloc(records: Sequence[LogRecord]) -> List[Dict[str, object]]:
    points: List[Dict[str, object]] = []
    for record in records:
        if record.tag != "SP_MALLOC" or record.ts is None:
            continue
        in_use = _int(record.kv, "inUse")
        if in_use is None:
            continue
        points.append(
            {
                "ts": record.ts,
                "ts_text": record.ts_text,
                "line": record.line_no,
                "in_use": in_use,
                "allocated": _int(record.kv, "allocated"),
                "blocks": _int(record.kv, "blocks"),
            }
        )
    return points


def summarize(records: Sequence[LogRecord]) -> Dict[str, object]:
    footprint = collect_footprint(records)
    malloc = collect_malloc(records)
    first = _first_ts(records)
    last = next((record for record in reversed(records) if record.ts is not None), None)
    footprint_peak = max(footprint, key=lambda point: point["bytes"]) if footprint else None
    malloc_peak = max(malloc, key=lambda point: point["in_use"]) if malloc else None
    return {
        "schema": "sp-logan/1",
        "source": records[0].source if records else None,
        "line_count": len(records),
        "window": {
            "start": first.ts_text if first else None,
            "end": last.ts_text if last else None,
            "duration_s": round(last.ts - first.ts, 3) if first and last else None,
        },
        "footprint": {
            "samples": len(footprint),
            "peak_bytes": footprint_peak["bytes"] if footprint_peak else None,
            "peak_ts": footprint_peak["ts_text"] if footprint_peak else None,
            "first_bytes": footprint[0]["bytes"] if footprint else None,
            "last_bytes": footprint[-1]["bytes"] if footprint else None,
        },
        "malloc": {
            "samples": len(malloc),
            "peak_in_use_bytes": malloc_peak["in_use"] if malloc_peak else None,
            "peak_in_use_ts": malloc_peak["ts_text"] if malloc_peak else None,
            "first_in_use_bytes": malloc[0]["in_use"] if malloc else None,
            "last_in_use_bytes": malloc[-1]["in_use"] if malloc else None,
            "last_allocated_bytes": malloc[-1]["allocated"] if malloc else None,
            "last_blocks": malloc[-1]["blocks"] if malloc else None,
        },
        "footprint_series": footprint,
        "malloc_series": malloc,
    }


def downsample(points: Sequence[Dict[str, object]], limit: int) -> Tuple[List[Dict[str, object]], int]:
    """Keep the first and last point and spread the rest, for readable text."""
    if limit <= 0 or len(points) <= limit:
        return list(points), 0
    if limit == 1:
        return [points[-1]], len(points) - 1
    step = (len(points) - 1) / (limit - 1)
    picked = [points[round(index * step)] for index in range(limit)]
    omitted = len(points) - len({id(point) for point in picked})
    return picked, omitted


def render_text(summary: Dict[str, object], max_points: int) -> str:
    lines: List[str] = []
    window = summary["window"]
    lines.append(f"source: {summary['source']}")
    lines.append(
        "window: {start} -> {end} ({duration}s, {records} records)".format(
            start=window["start"], end=window["end"], duration=window["duration_s"],
            records=summary["line_count"],
        )
    )
    footprint = summary["footprint"]
    lines.append(
        "footprint: samples={samples} peak={peak} MiB ({peak_bytes} bytes) at {peak_ts}".format(
            samples=footprint["samples"],
            peak=_fmt_mib(footprint["peak_bytes"]),
            peak_bytes=footprint["peak_bytes"] if footprint["peak_bytes"] is not None else "n/a",
            peak_ts=footprint["peak_ts"],
        )
    )
    lines.append(
        "          first={first} MiB last={last} MiB".format(
            first=_fmt_mib(footprint["first_bytes"]), last=_fmt_mib(footprint["last_bytes"])
        )
    )
    malloc = summary["malloc"]
    lines.append(
        "malloc: samples={samples} first={first} MiB last={last} MiB peak={peak} MiB "
        "(at {peak_ts}) last_blocks={blocks}".format(
            samples=malloc["samples"],
            first=_fmt_mib(malloc["first_in_use_bytes"]),
            last=_fmt_mib(malloc["last_in_use_bytes"]),
            peak=_fmt_mib(malloc["peak_in_use_bytes"]),
            peak_ts=malloc["peak_in_use_ts"],
            blocks=malloc["last_blocks"],
        )
    )
    series = summary["malloc_series"]
    if series:
        picked, omitted = downsample(series, max_points)
        lines.append("malloc series (ts, in_use MiB, allocated MiB, blocks):")
        for index, point in enumerate(picked):
            lines.append(
                "  {ts}  {in_use:>10}  {allocated:>10}  {blocks:>8}".format(
                    ts=point["ts_text"],
                    in_use=_fmt_mib(point["in_use"]),
                    allocated=_fmt_mib(point["allocated"]),
                    blocks=point["blocks"] if point["blocks"] is not None else "-",
                )
            )
            if omitted and index == 0:
                lines.append(f"  ... {omitted} samples omitted ...")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="logan",
        description="Offline footprint and malloc triage for a Slashplayed session log.",
    )
    parser.add_argument("log", help="spconsole.log or sp-metal-diag.log (read-only)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    parser.add_argument(
        "--max-points",
        type=int,
        default=40,
        help="cap the text malloc series length (0 = every sample; JSON is never capped)",
    )
    args = parser.parse_args(argv)
    try:
        records = parse_file(args.log)
    except OSError as error:
        print(f"logan: cannot read {args.log}: {error}", file=sys.stderr)
        return 2
    if not records:
        print(f"logan: no lines in {args.log}", file=sys.stderr)
        return 2
    summary = summarize(records)
    if args.json:
        json.dump(summary, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print(render_text(summary, args.max_points))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
