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


def _fmt_rate(value: Optional[float]) -> str:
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


def collect_metal(records: Sequence[LogRecord]) -> List[Dict[str, object]]:
    """Metal totals as `SP_MEM` records them: device allocation and the shim ledger."""
    points: List[Dict[str, object]] = []
    for record in records:
        if record.tag != "SP_MEM" or record.ts is None:
            continue
        device = _int(record.kv, "deviceCurrentAllocatedSize")
        tracked = _int(record.kv, "metalTracked")
        if device is None and tracked is None:
            continue
        points.append(
            {
                "ts": record.ts,
                "ts_text": record.ts_text,
                "line": record.line_no,
                "device_current_allocated": device,
                "metal_tracked": tracked,
            }
        )
    return points


def collect_metal_summary(records: Sequence[LogRecord]) -> List[Dict[str, object]]:
    """`SP_BC_FALLBACK summary` rows: textures, staging, and heap accounting."""
    rows: List[Dict[str, object]] = []
    for record in records:
        if record.tag != "SP_BC_FALLBACK" or record.ts is None:
            continue
        if "textureLiveBytes" not in record.kv:
            continue  # the one-line "enabled" record has no counters
        rows.append(
            {
                "ts": record.ts,
                "ts_text": record.ts_text,
                "line": record.line_no,
                "textures_created": _int(record.kv, "textures"),
                "texture_frees": _int(record.kv, "textureFrees"),
                "texture_live": _int(record.kv, "textureLive"),
                "texture_live_bytes": _int(record.kv, "textureLiveBytes"),
                "staging_peak_bytes": _int(record.kv, "stagingPeakBytes"),
                "staging_live_bytes": _int(record.kv, "stagingLiveBytes"),
                "heaps": _int(record.kv, "heaps"),
                "heap_bytes": _int(record.kv, "heapBytes"),
                "device_current_allocated": _int(record.kv, "deviceCurrentAllocatedSize"),
            }
        )
    return rows


def summarize_metal(records: Sequence[LogRecord]) -> Dict[str, object]:
    points = collect_metal(records)
    rows = collect_metal_summary(records)
    device_peak = max(
        (point for point in points if point["device_current_allocated"] is not None),
        key=lambda point: point["device_current_allocated"],
        default=None,
    )
    tracked_peak = max(
        (point for point in points if point["metal_tracked"] is not None),
        key=lambda point: point["metal_tracked"],
        default=None,
    )
    live_peak = max(
        (row for row in rows if row["texture_live_bytes"] is not None),
        key=lambda row: row["texture_live_bytes"],
        default=None,
    )
    staging_peak = max(
        (row for row in rows if row["staging_peak_bytes"] is not None),
        key=lambda row: row["staging_peak_bytes"],
        default=None,
    )
    last_row = rows[-1] if rows else None
    last_point = points[-1] if points else None
    return {
        "samples": len(points),
        "summary_samples": len(rows),
        "peak_device_current_allocated_bytes": device_peak["device_current_allocated"] if device_peak else None,
        "peak_device_current_allocated_ts": device_peak["ts_text"] if device_peak else None,
        "last_device_current_allocated_bytes": last_point["device_current_allocated"] if last_point else None,
        "peak_metal_tracked_bytes": tracked_peak["metal_tracked"] if tracked_peak else None,
        "peak_metal_tracked_ts": tracked_peak["ts_text"] if tracked_peak else None,
        "last_metal_tracked_bytes": last_point["metal_tracked"] if last_point else None,
        "max_texture_live_bytes": live_peak["texture_live_bytes"] if live_peak else None,
        "max_texture_live_ts": live_peak["ts_text"] if live_peak else None,
        "last_textures_live": last_row["texture_live"] if last_row else None,
        "last_textures_created": last_row["textures_created"] if last_row else None,
        "last_texture_frees": last_row["texture_frees"] if last_row else None,
        "max_staging_peak_bytes": staging_peak["staging_peak_bytes"] if staging_peak else None,
        "last_staging_live_bytes": last_row["staging_live_bytes"] if last_row else None,
        "last_heaps": last_row["heaps"] if last_row else None,
        "last_heap_bytes": last_row["heap_bytes"] if last_row else None,
        "metal_series": points,
        "summary_series": rows,
    }


def _unwrap_series(points: Sequence[Dict[str, object]], key: str) -> List[Tuple[float, int]]:
    """Turn wall-clock samples into an increasing seconds axis (past midnight too)."""
    series: List[Tuple[float, int]] = []
    offset = 0.0
    previous: Optional[float] = None
    for point in points:
        value = point.get(key)
        ts = point.get("ts")
        if value is None or ts is None:
            continue
        moment = float(ts) + offset
        while previous is not None and moment < previous - 43200:
            offset += 86400
            moment += 86400
        series.append((moment, int(value)))
        previous = moment
    return series


def growth(series: Sequence[Tuple[float, int]], window_s: float = 30.0) -> Dict[str, object]:
    """Overall slope and the steepest slope inside any `window_s` span."""
    if len(series) < 2:
        return {
            "overall_bytes_per_s": None,
            "peak_window_bytes_per_s": None,
            "peak_window_start": None,
            "peak_window_end": None,
            "last_window_delta_bytes": None,
            "window_s": window_s,
        }
    first_t, first_v = series[0]
    last_t, last_v = series[-1]
    span = last_t - first_t
    overall = (last_v - first_v) / span if span > 0 else None
    best: Optional[Tuple[float, float, float]] = None  # rate, start, end
    for index, (start_t, start_v) in enumerate(series):
        for end_t, end_v in series[index + 1:]:
            elapsed = end_t - start_t
            if elapsed <= 0:
                continue
            if elapsed > window_s:
                break
            rate = (end_v - start_v) / elapsed
            if best is None or rate > best[0]:
                best = (rate, start_t, end_t)
    tail = next((point for point in series if point[0] >= last_t - window_s), series[-1])
    return {
        "overall_bytes_per_s": overall,
        "peak_window_bytes_per_s": best[0] if best else None,
        "peak_window_start": best[1] if best else None,
        "peak_window_end": best[2] if best else None,
        "last_window_delta_bytes": last_v - tail[1],
        "window_s": window_s,
    }


def _stack_parts(stack: str) -> List[str]:
    return [part.strip() for part in stack.split(",") if part.strip()]


def collect_callsites(records: Sequence[LogRecord]) -> List[Dict[str, object]]:
    """Group `SP_ALLOC_TOP` rows by their five-frame stack.

    The group hash (`site`/`site5`) changes with ASLR, so stacks are the stable
    key. With T009-K logs the rows are already grouped by five frames
    (`rank=site5`); older logs print per four-frame site rows and this function
    sums the sites that share a stack. Only one ranking is used per session:
    `rank=live`, not the `rank=growth` dump printed at the same second. Top-N
    truncation still applies: absence from a snapshot is not proof of zero.
    """
    rows = [record for record in records if record.tag == "SP_ALLOC_TOP" and "stack" in record.kv]
    site5_rows = [record for record in rows if record.kv.get("rank") == "site5"]
    live_rows = [record for record in rows if record.kv.get("rank") == "live"]
    chosen = site5_rows or live_rows
    groups: Dict[Tuple[str, ...], Dict[str, object]] = {}
    for record in chosen:
        order = record.ts if record.ts is not None else 1e9 + record.line_no
        key = tuple(_stack_parts(record.kv["stack"]))
        site = record.kv.get("site") or record.kv.get("site5") or f"line{record.line_no}"
        group = groups.setdefault(
            key,
            {
                "stack": list(key),
                "sites": {},
                "site_order": {},
                "per_snapshot": {},
                "ts_text": {},
                "names": set(),
            },
        )
        live = _int(record.kv, "live") or 0
        bucket = group["per_snapshot"].setdefault(order, {})
        previous = bucket.get(site)
        if previous is None or live > previous["live"]:
            bucket[site] = {
                "live": live,
                "peak": _int(record.kv, "peak") or 0,
                "blocks": _int(record.kv, "blocks") or 0,
                "delta": _int(record.kv, "delta") or 0,
            }
        group["ts_text"][order] = record.ts_text
        if order >= group["site_order"].get(site, float("-inf")):
            group["sites"][site] = record.kv
            group["site_order"][site] = order
        for field in ("firstName", "lastName"):
            name = record.kv.get(field)
            if name and name != "-":
                group["names"].add(name)

    out: List[Dict[str, object]] = []
    for group in groups.values():
        snapshots: List[Dict[str, object]] = []
        for order, bucket in sorted(group["per_snapshot"].items()):
            snapshots.append(
                {
                    "ts_text": group["ts_text"].get(order),
                    "live": sum(entry["live"] for entry in bucket.values()),
                    "peak": sum(entry["peak"] for entry in bucket.values()),
                    "blocks": sum(entry["blocks"] for entry in bucket.values()),
                    "delta": sum(entry["delta"] for entry in bucket.values()),
                }
            )
        lives = [snapshot["live"] for snapshot in snapshots]
        observed_peak = max(lives) if lives else 0
        first_live = lives[0] if lives else 0
        last_live = lives[-1] if lives else 0
        if observed_peak == 0:
            trend = "unknown"
        elif last_live == 0:
            trend = "transient"
        elif last_live > first_live + max(8 * MIB, first_live // 10):
            trend = "growing"
        elif last_live >= max(1, int(first_live * 0.8)) and last_live >= observed_peak // 2:
            trend = "sustained"
        elif last_live <= observed_peak // 2:
            trend = "declined"
        else:
            trend = "mixed"
        totals: Dict[str, int] = {"allocs": 0, "frees": 0, "reallocs": 0, "realloc_bytes": 0}
        lifetime_weight = 0
        lifetime_total = 0
        for kv in group["sites"].values():
            for field, target in (("allocs", "allocs"), ("frees", "frees"),
                                  ("reallocs", "reallocs"), ("reallocBytes", "realloc_bytes")):
                totals[target] += _int(kv, field) or 0
            mean_lifetime = _int(kv, "meanLifetimeUs") or 0
            lifetime_total += mean_lifetime * (_int(kv, "allocs") or 0)
            lifetime_weight += _int(kv, "allocs") or 0
        first = snapshots[0] if snapshots else {}
        last = snapshots[-1] if snapshots else {}
        out.append(
            {
                "stack": group["stack"],
                "stack_text": ",".join(group["stack"]),
                "site_hashes": sorted(group["sites"]),
                "snapshots": len(snapshots),
                "first_ts": first.get("ts_text"),
                "last_ts": last.get("ts_text"),
                "first_live_bytes": first_live,
                "last_live_bytes": last_live,
                "observed_peak_live_bytes": observed_peak,
                "blocks_last": last.get("blocks", 0),
                "delta_last_bytes": last.get("delta", 0),
                "allocs": totals["allocs"],
                "frees": totals["frees"],
                "reallocs": totals["reallocs"],
                "realloc_bytes": totals["realloc_bytes"],
                "mean_lifetime_us": (lifetime_total // lifetime_weight) if lifetime_weight else None,
                "thread_names": sorted(group["names"]),
                "trend": trend,
            }
        )
    out.sort(key=lambda item: (-int(item["last_live_bytes"]), -int(item["observed_peak_live_bytes"])))
    return out

_STATS_FULL_RE = re.compile(
    r"stats:\s+(?P<fps>[0-9.]+)\s+fps,\s+worst\s+(?P<worst>\d+)\s+ms,"
    r"\s+(?P<slow>\d+)\s+over\s+50\s+ms\s*\|\s*gpu\s+(?P<gpu>[0-9.]+)%"
    r"\s+\((?P<gpu_ms>[0-9.]+)\s+ms/frame,\s+(?P<buffers>\d+)\s+buffers\)"
    r"\s*\|\s*cpu\s+(?P<cpu>[0-9.]+)%\s+\((?P<threads>\d+)\s+threads:.*?\)"
    r"\s*\|\s*footprint\s+(?P<footprint>\d+)\s+MB\s+\(peak\s+(?P<peak>\d+)\),"
    r"\s+(?P<left>\d+)\s+MB\s+left\s*\|\s*thermal\s+(?P<thermal>[^|]+?)\s*\|"
    r"\s*vmResident=(?P<resident>\d+)\s+vmInternal=(?P<internal>\d+)"
    r"\s+vmCompressed=(?P<compressed>\d+)",
    re.DOTALL,
)


def collect_stats(records: Sequence[LogRecord]) -> List[Dict[str, object]]:
    points: List[Dict[str, object]] = []
    names = {
        "fps": "fps", "worst": "worst_ms", "slow": "over_50ms", "gpu": "gpu_percent",
        "gpu_ms": "gpu_ms_per_frame", "buffers": "gpu_buffers", "cpu": "cpu_percent",
        "threads": "thread_count", "footprint": "footprint_mb", "peak": "peak_mb",
        "left": "left_mb", "thermal": "thermal", "resident": "resident",
        "internal": "internal", "compressed": "compressed",
    }
    float_fields = {"fps", "gpu", "gpu_ms", "cpu"}
    string_fields = {"thermal"}
    # The frame-time tail arrived later than the base stats line and older
    # sessions stop before it, so each field is optional and read separately.
    tail_fields = {
        "p50Ms": ("p50_ms", int),
        "p95Ms": ("p95_ms", int),
        "p99Ms": ("p99_ms", int),
        "over33Ms": ("over_33ms", int),
        "gpuSum": ("gpu_sum_percent", lambda value: float(value.rstrip("%"))),
        "bcUploadBuffers": ("bc_upload_buffers", int),
        "bcUploadBufferSumMs": ("bc_upload_sum_ms", float),
        "gpuEvictedRanges": ("gpu_evicted_ranges", int),
        "gpuClippedBuffers": ("gpu_clipped_buffers", int),
    }
    for record in records:
        if record.tag != "stats":
            continue
        match = _STATS_FULL_RE.search(record.raw)
        if not match:
            continue
        point: Dict[str, object] = {
            "ts": record.ts,
            "ts_text": record.ts_text,
            "line": record.line_no,
        }
        for source, target in names.items():
            raw = match.group(source)
            if raw is None:
                point[target] = None
            elif source in string_fields:
                point[target] = raw
            elif source in float_fields:
                point[target] = float(raw)
            else:
                point[target] = int(raw)
        point["thermal"] = (point["thermal"] or "").strip()
        tail = parse_kv(record.raw)
        for source, (target, cast) in tail_fields.items():
            raw = tail.get(source)
            try:
                point[target] = cast(raw) if raw is not None else None
            except ValueError:
                point[target] = None
        points.append(point)
    return points


def summarize_stats(records: Sequence[LogRecord]) -> Dict[str, object]:
    points = collect_stats(records)
    if not points:
        return {
            "samples": 0, "series": [],
            "fps_mean": None, "fps_min": None, "fps_max": None,
            "p95_ms_max": None, "p99_ms_max": None,
            "over_50ms_total": None, "last": None,
        }
    fps = [point["fps"] for point in points if point["fps"] is not None]
    p95 = [point["p95_ms"] for point in points if point.get("p95_ms") is not None]
    p99 = [point["p99_ms"] for point in points if point.get("p99_ms") is not None]
    over = [point["over_50ms"] for point in points if point.get("over_50ms") is not None]
    last = points[-1]
    return {
        "samples": len(points),
        "fps_mean": round(sum(fps) / len(fps), 3) if fps else None,
        "fps_min": min(fps) if fps else None,
        "fps_max": max(fps) if fps else None,
        "p95_ms_max": max(p95) if p95 else None,
        "p99_ms_max": max(p99) if p99 else None,
        "over_50ms_total": sum(over) if over else None,
        "last": {
            "ts": last.get("ts_text"),
            "fps": last.get("fps"),
            "p50_ms": last.get("p50_ms"),
            "p95_ms": last.get("p95_ms"),
            "p99_ms": last.get("p99_ms"),
            "footprint_mb": last.get("footprint_mb"),
            "thermal": last.get("thermal"),
        },
        "series": points,
    }


_FOOTPRINT_MB_RE = re.compile(r"footprint\s+(\d+)\s+MB\s+\(peak\s+(\d+)\)")


def summarize_warnings(records: Sequence[LogRecord]) -> Dict[str, object]:
    lifecycle: List[Dict[str, object]] = []
    pressure: List[Dict[str, object]] = []
    sources: List[Dict[str, object]] = []
    for record in records:
        if record.tag == "lifecycle" and _WARNING_RE.search(record.raw):
            match = _FOOTPRINT_MB_RE.search(record.raw)
            lifecycle.append(
                {
                    "ts": record.ts_text,
                    "line": record.line_no,
                    "footprint_mb": int(match.group(1)) if match else None,
                    "peak_mb": int(match.group(2)) if match else None,
                }
            )
        elif record.tag == "SP_MEM_PRESSURE":
            pressure.append(
                {
                    "ts": record.ts_text,
                    "line": record.line_no,
                    "source": record.kv.get("source"),
                    "level": record.kv.get("level"),
                    "warnings": _int(record.kv, "warnings"),
                    "footprint": _int(record.kv, "phys_footprint"),
                }
            )
        elif record.tag == "SP_MEM_SOURCE" and record.kv.get("event") == "warning":
            sources.append(
                {
                    "ts": record.ts_text,
                    "line": record.line_no,
                    "count": _int(record.kv, "count"),
                    "dropped": _int(record.kv, "dropped"),
                    "legacy_available": _int(record.kv, "legacyAvailable"),
                }
            )
    timestamps = [item["ts"] for item in lifecycle + pressure if item["ts"]]
    return {
        "lifecycle_count": len(lifecycle),
        "max_pressure_warnings": max(
            (item["warnings"] for item in pressure if item["warnings"] is not None), default=None
        ),
        "source_warning_rows": len(sources),
        "first_ts": timestamps[0] if timestamps else None,
        "last_ts": timestamps[-1] if timestamps else None,
        "lifecycle": lifecycle,
        "pressure": pressure,
        "sources": sources,
    }


_PROFILE_RE = re.compile(r"build=(\S+)\s+profile=(\S+)\s+textureBackend=(\S+)")
_PROFILE_DRAWABLE_RE = re.compile(r"real=drawable:(\S+)")
_DEVICE_RE = re.compile(r"hw\.machine=([^} ]+)")
_GPU_RE = re.compile(r'device="([^"]*)"')
_PREFLIGHT_RE = re.compile(
    r"hardware=(?P<hardware>.+?)\s+nativeBC=(?P<native_bc>\d+)\s+backend=(?P<backend>\S+)"
    r"\s+profile=(?P<profile>\S+)\s+preset=(?P<preset>\S+)\s+resolution=(?P<resolution>\S+)"
    r"\s+renderScale=(?P<render_scale>\S+)\s+textures=(?P<textures>\S+)"
)
_RESOLUTION_RE = re.compile(
    r"requested=(?P<requested>\S+).*?drawable=(?P<drawable>\S+)\s+"
    r"renderScale=(?P<render_scale>\S+).*?largestRT=(?P<largest_rt>\S+)"
)
_GRAPHICS_RE = re.compile(r"cvar=(?P<cvar>\S+).*?\beffective=(?P<effective>\S+)")


def summarize_session(records: Sequence[LogRecord]) -> Dict[str, object]:
    """Identity of the run, as the launcher and the Metal shim print it."""
    session: Dict[str, object] = {
        "build": None, "device": None, "gpu": None, "profile": None,
        "texture_backend": None, "preset": None, "native_bc": None,
        "backend": None, "resolution": None, "render_scale": None,
        "drawable": None, "largest_rt": None, "alloc_trace": None,
    }
    for record in records:
        if record.tag == "SP_A16_PROFILE":
            match = _PROFILE_RE.search(record.raw)
            if match and not session["build"]:
                session["build"] = match.group(1)
                session["profile"] = match.group(2)
                session["texture_backend"] = match.group(3)
            device = _DEVICE_RE.search(record.raw)
            if device and not session["device"]:
                session["device"] = device.group(1)
            gpu = _GPU_RE.search(record.raw)
            if gpu and not session["gpu"]:
                session["gpu"] = gpu.group(1)
            drawable = _PROFILE_DRAWABLE_RE.search(record.raw)
            if drawable:
                session["drawable"] = drawable.group(1)
        elif record.tag == "SP_METAL_DIAG":
            gpu = _GPU_RE.search(record.raw)
            if gpu and not session["gpu"]:
                session["gpu"] = gpu.group(1)
        elif record.tag == "SP_PREFLIGHT":
            match = _PREFLIGHT_RE.search(record.raw)
            if match:
                session["native_bc"] = int(match.group("native_bc"))
                session["backend"] = match.group("backend")
                session["profile"] = match.group("profile")
                session["preset"] = match.group("preset")
                session["resolution"] = match.group("resolution")
                session["render_scale"] = match.group("render_scale")
        elif record.tag == "SP_RESOLUTION":
            match = _RESOLUTION_RE.search(record.raw)
            if match:
                session["drawable"] = match.group("drawable")
                session["render_scale"] = match.group("render_scale")
                session["largest_rt"] = match.group("largest_rt")
        elif record.tag == "SP_ALLOC_COVER":
            pass
        elif record.tag == "SP_MEM_TRIM":
            pass
        if record.tag == "SP_GRAPHICS" and record.kv.get("cvar") == "RenderScale":
            session["render_scale"] = record.kv.get("effective") or session["render_scale"]
    alloc_trace = next(
        (record.kv.get("SP_ALLOC_TRACE") for record in records
         if record.tag == "SP_PREFLIGHT" and "SP_ALLOC_TRACE" in record.kv),
        None,
    )
    session["alloc_trace"] = int(alloc_trace) if alloc_trace is not None else None
    return session


def summarize_staging(records: Sequence[LogRecord]) -> Dict[str, object]:
    rows = [record for record in records if record.tag == "SP_BC_STAGING"]
    batches = [record for record in records if record.tag == "SP_BC_BATCH"]
    summaries = [
        record for record in records
        if record.tag == "SP_BC_FALLBACK" and "stagingPeakBytes" in record.kv
    ]
    pending_peak = max((_int(row.kv, "pendingPeak") or 0 for row in rows), default=None)
    at_peak_pending = max((_int(row.kv, "atPeakPending") or 0 for row in rows), default=None)
    at_peak_in_flight = max((_int(row.kv, "atPeakInFlight") or 0 for row in rows), default=None)
    last = rows[-1] if rows else None
    summary_last = summaries[-1] if summaries else None
    return {
        "samples": len(rows),
        "pending_peak_bytes": pending_peak,
        "at_peak_pending_bytes": at_peak_pending,
        "at_peak_in_flight_bytes": at_peak_in_flight,
        "last_pending_bytes": _int(last.kv, "pending") if last else None,
        "last_in_flight_bytes": _int(last.kv, "inFlight") if last else None,
        "staging_peak_bytes": _int(summary_last.kv, "stagingPeakBytes") if summary_last else None,
        "staging_limit_hits": _int(summary_last.kv, "stagingLimitHits") if summary_last else None,
        "over_limit": _int(summary_last.kv, "overLimit") if summary_last else None,
        "over_limit_bytes": _int(summary_last.kv, "overLimitBytes") if summary_last else None,
        "dropped": _int(summary_last.kv, "dropped") if summary_last else None,
        "metal_allocation_failures": _int(summary_last.kv, "metalAllocationFailures") if summary_last else None,
        "cpu_allocation_failures": _int(summary_last.kv, "cpuAllocationFailures") if summary_last else None,
        "layout_failures": _int(summary_last.kv, "layoutFailures") if summary_last else None,
        "max_batch_bytes": max((_int(row.kv, "maxBytes") or 0 for row in batches), default=None),
        "max_batch_uploads": max((_int(row.kv, "maxUploads") or 0 for row in batches), default=None),
        "padding_bytes": max((_int(row.kv, "paddingBytes") or 0 for row in batches), default=None),
        "allocations_below_64k": max(
            (_int(row.kv, "allocationsBelow64KiB") or 0 for row in batches), default=None
        ),
        "series": [
            {
                "ts": row.ts_text,
                "pending": _int(row.kv, "pending"),
                "in_flight": _int(row.kv, "inFlight"),
                "pending_peak": _int(row.kv, "pendingPeak"),
                "at_peak_pending": _int(row.kv, "atPeakPending"),
                "at_peak_in_flight": _int(row.kv, "atPeakInFlight"),
            }
            for row in rows
        ],
    }


def _last_change(series: Sequence[Dict[str, object]], key: str) -> Optional[Dict[str, object]]:
    """Age of the last printed value: a lower bound on how stale the sample is."""
    if not series:
        return None
    last = series[-1]
    value, moment = last.get(key), last.get("ts_value")
    if value is None or moment is None:
        return None
    first_same = len(series) - 1
    while first_same > 0 and series[first_same - 1].get(key) == value:
        first_same -= 1
    changed = series[first_same]
    changed_at = changed.get("ts_value")
    return {
        "last_change_ts": changed.get("ts"),
        "age_s": round(moment - changed_at, 3) if changed_at is not None else None,
    }


def summarize_coverage(records: Sequence[LogRecord]) -> Dict[str, object]:
    rows = [record for record in records if record.tag == "SP_ALLOC_COVER"]
    series = [
        {
            "ts": row.ts_text,
            "ts_value": row.ts,
            "tracked": _int(row.kv, "tracked"),
            "tracked_heap": _int(row.kv, "trackedHeap"),
            "tracked_vm": _int(row.kv, "trackedVM"),
            "malloc_large": _int(row.kv, "mallocLarge"),
            "zone_in_use": _int(row.kv, "zoneInUse"),
            "dropped": _int(row.kv, "dropped"),
            "phantom": _int(row.kv, "phantom"),
            "free_calls": _int(row.kv, "freeCalls"),
            "free_matched": _int(row.kv, "freeMatched"),
            "free_ignored": _int(row.kv, "freeIgnored"),
            "free_skipped": _int(row.kv, "freeSkipped"),
            "reallocs": _int(row.kv, "reallocs"),
            "reused": _int(row.kv, "reused"),
            "replaced": _int(row.kv, "replaced"),
            "blocks_used": _int(row.kv, "blocksUsed"),
            "blocks_limit": _int(row.kv, "blocksLimit"),
            "sites_used": _int(row.kv, "sitesUsed"),
            "sites_limit": _int(row.kv, "sitesLimit"),
        }
        for row in rows
    ]
    last = series[-1] if series else None
    tracked_heap = last["tracked_heap"] if last else None
    malloc_large = last["malloc_large"] if last else None
    zone_in_use = last["zone_in_use"] if last else None
    ratio_large = (
        tracked_heap / malloc_large
        if tracked_heap is not None and malloc_large not in (None, 0) else None
    )
    ratio_zone = (
        tracked_heap / zone_in_use
        if tracked_heap is not None and zone_in_use not in (None, 0) else None
    )
    # The tracker counts logical live bytes (requested). `mallocLarge` is one
    # VM tag's dirty+swapped pages, sampled only at SP_VM_TAGS, so it is a
    # lower-frequency physical counter, not a ceiling for the tracker.
    # `zoneInUse` is the allocator's own total and is the only fair ceiling here.
    sanity_zone = (
        tracked_heap <= zone_in_use
        if tracked_heap is not None and zone_in_use is not None else None
    )
    sanity_large = (
        tracked_heap <= malloc_large
        if tracked_heap is not None and malloc_large is not None else None
    )
    if sanity_zone is None:
        verdict = "unavailable"
    elif sanity_zone:
        verdict = "ok"
    else:
        verdict = "tracked_above_zone"
    cover_ts = last["ts_value"] if last else None
    references = {
        "malloc_large": _last_change(series, "malloc_large"),
        "zone_in_use": _last_change(series, "zone_in_use"),
    }
    for name, tag in (("malloc_large", "SP_VM_TAGS"), ("zone_in_use", "SP_MALLOC_ZONES")):
        if references[name] is None:
            references[name] = {}
        times = [record.ts for record in records if record.tag == tag and record.ts is not None]
        references[name]["sample_age_s"] = (
            round(cover_ts - max(times), 3)
            if times and cover_ts is not None and max(times) <= cover_ts else None
        )
    return {
        "samples": len(rows),
        "last": last,
        "tracked_to_malloc_large": ratio_large,
        "tracked_to_zone_in_use": ratio_zone,
        "sanity_ok": sanity_zone,
        "sanity_ok_vs_malloc_large": sanity_large,
        "verdict": verdict,
        "references": references,
        "max_dropped": max((row["dropped"] or 0 for row in series), default=None),
        "max_phantom": max((row["phantom"] or 0 for row in series), default=None),
        "max_free_ignored": max((row["free_ignored"] or 0 for row in series), default=None),
        "max_free_skipped": max((row["free_skipped"] or 0 for row in series), default=None),
        "max_reused": max((row["reused"] or 0 for row in series), default=None),
        "max_replaced": max((row["replaced"] or 0 for row in series), default=None),
        "max_reallocs": max((row["reallocs"] or 0 for row in series), default=None),
        "series": series,
    }


def compare_sessions(summaries: Sequence[Dict[str, object]]) -> Dict[str, object]:
    """Side-by-side metrics for two or more analysed sessions (first is baseline)."""
    metrics = [
        ("footprint_peak_bytes", "peak footprint", lambda s: s["footprint"]["peak_bytes"]),
        ("malloc_last_in_use_bytes", "malloc last in use", lambda s: s["malloc"]["last_in_use_bytes"]),
        ("malloc_peak_in_use_bytes", "malloc peak in use", lambda s: s["malloc"]["peak_in_use_bytes"]),
        ("metal_peak_device_bytes", "Metal device peak", lambda s: s["metal"]["peak_device_current_allocated_bytes"]),
        ("metal_peak_tracked_bytes", "Metal ledger peak", lambda s: s["metal"]["peak_metal_tracked_bytes"]),
        ("staging_peak_bytes", "staging peak", lambda s: s["staging"]["pending_peak_bytes"]),
        ("fps_mean", "fps mean", lambda s: s["stats"]["fps_mean"]),
        ("p95_ms_max", "p95 max", lambda s: s["stats"]["p95_ms_max"]),
        ("warnings_lifecycle", "memory warnings", lambda s: s["warnings"]["lifecycle_count"]),
        ("coverage_ratio", "tracked/zoneInUse", lambda s: s["coverage"]["tracked_to_zone_in_use"]),
    ]
    sessions = []
    for summary in summaries:
        top = summary["callsites"][0] if summary["callsites"] else None
        sessions.append(
            {
                "source": summary["source"],
                "session": summary["session"],
                "window": summary["window"],
                "top_callsite": {
                    "stack": top["stack_text"],
                    "last_live_bytes": top["last_live_bytes"],
                    "trend": top["trend"],
                } if top else None,
            }
        )
    deltas = []
    baseline = summaries[0]
    for index, summary in enumerate(summaries[1:], 1):
        for key, label, getter in metrics:
            try:
                first = getter(baseline)
                other = getter(summary)
            except (KeyError, TypeError):
                continue
            delta = other - first if isinstance(first, (int, float)) and isinstance(other, (int, float)) else None
            percent = (
                (delta / first * 100.0)
                if delta is not None and isinstance(first, (int, float)) and first not in (0, None)
                else None
            )
            deltas.append(
                {
                    "metric": key,
                    "label": label,
                    "baseline": first,
                    "session": index,
                    "value": other,
                    "delta": delta,
                    "percent": percent,
                }
            )
    return {"schema": "sp-logan-compare/1", "sessions": sessions, "deltas": deltas}


def render_compare(report: Dict[str, object]) -> str:
    lines: List[str] = []
    for index, session in enumerate(report["sessions"]):
        identity = session["session"]
        lines.append(
            "session {index}: {source}\n  build={build} device={device} profile={profile} "
            "preset={preset} backend={backend} drawable={drawable}".format(
                index=index, source=session["source"], build=identity.get("build"),
                device=identity.get("device"), profile=identity.get("profile"),
                preset=identity.get("preset"), backend=identity.get("backend"),
                drawable=identity.get("drawable"),
            )
        )
        top = session.get("top_callsite")
        if top:
            lines.append(
                "  top callsite: {live} MiB {trend} {stack}".format(
                    live=_fmt_mib(top["last_live_bytes"]), trend=top["trend"], stack=top["stack"]
                )
            )
    if len(report["sessions"]) > 1:
        lines.append("deltas vs session 0:")
        for row in report["deltas"]:
            value = row["value"]
            baseline = row["baseline"]
            if row["metric"] in ("footprint_peak_bytes", "malloc_last_in_use_bytes",
                                 "malloc_peak_in_use_bytes", "metal_peak_device_bytes",
                                 "metal_peak_tracked_bytes", "staging_peak_bytes"):
                shown = f"{_fmt_mib(value)} MiB vs {_fmt_mib(baseline)} MiB"
                change = f"{_fmt_mib(row['delta'])} MiB"
            elif row["percent"] is not None:
                shown = f"{value} vs {baseline}"
                change = f"{row['delta']:+.3f} ({row['percent']:+.1f}%)"
            else:
                shown = f"{value} vs {baseline}"
                change = f"{row['delta']:+}" if row["delta"] is not None else "n/a"
            lines.append(f"  {row['label']:<22} {shown:<34} {change}")
    return "\n".join(lines)


def summarize(records: Sequence[LogRecord]) -> Dict[str, object]:
    footprint = collect_footprint(records)
    malloc = collect_malloc(records)
    metal = summarize_metal(records)
    first = _first_ts(records)
    last = next((record for record in reversed(records) if record.ts is not None), None)
    footprint_peak = max(footprint, key=lambda point: point["bytes"]) if footprint else None
    malloc_peak = max(malloc, key=lambda point: point["in_use"]) if malloc else None
    footprint_growth = growth(_unwrap_series(footprint, "bytes"))
    malloc_growth = growth(_unwrap_series(malloc, "in_use"))
    callsites = collect_callsites(records)
    stats = summarize_stats(records)
    warnings = summarize_warnings(records)
    session = summarize_session(records)
    staging = summarize_staging(records)
    coverage = summarize_coverage(records)
    return {
        "schema": "sp-logan/1",
        "source": records[0].source if records else None,
        "line_count": len(records),
        "session": session,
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
            "growth": footprint_growth,
        },
        "malloc": {
            "samples": len(malloc),
            "peak_in_use_bytes": malloc_peak["in_use"] if malloc_peak else None,
            "peak_in_use_ts": malloc_peak["ts_text"] if malloc_peak else None,
            "first_in_use_bytes": malloc[0]["in_use"] if malloc else None,
            "last_in_use_bytes": malloc[-1]["in_use"] if malloc else None,
            "last_allocated_bytes": malloc[-1]["allocated"] if malloc else None,
            "last_blocks": malloc[-1]["blocks"] if malloc else None,
            "growth": malloc_growth,
        },
        "footprint_series": footprint,
        "malloc_series": malloc,
        "metal": metal,
        "callsites": callsites,
        "stats": stats,
        "warnings": warnings,
        "staging": staging,
        "coverage": coverage,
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
    session = summary["session"]
    lines.append(
        "session: build={build} device={device} profile={profile} preset={preset} "
        "backend={backend} drawable={drawable} renderScale={scale} trace={trace}".format(
            build=session.get("build"), device=session.get("device"), profile=session.get("profile"),
            preset=session.get("preset"), backend=session.get("backend"),
            drawable=session.get("drawable"), scale=session.get("render_scale"),
            trace=session.get("alloc_trace"),
        )
    )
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
    metal = summary["metal"]
    lines.append(
        "metal: samples={samples} peak_device={device} MiB (at {device_ts}) "
        "peak_tracked={tracked} MiB last_device={last_device} MiB".format(
            samples=metal["samples"],
            device=_fmt_mib(metal["peak_device_current_allocated_bytes"]),
            device_ts=metal["peak_device_current_allocated_ts"],
            tracked=_fmt_mib(metal["peak_metal_tracked_bytes"]),
            last_device=_fmt_mib(metal["last_device_current_allocated_bytes"]),
        )
    )
    lines.append(
        "       textures_live={live} MiB created={created} frees={frees} "
        "staging_peak={staging} MiB heaps={heaps} ({heap_bytes} MiB)".format(
            live=_fmt_mib(metal["max_texture_live_bytes"]),
            created=metal["last_textures_created"],
            frees=metal["last_texture_frees"],
            staging=_fmt_mib(metal["max_staging_peak_bytes"]),
            heaps=metal["last_heaps"],
            heap_bytes=_fmt_mib(metal["last_heap_bytes"]),
        )
    )
    series = summary["malloc_series"]
    footprint_growth = summary["footprint"]["growth"]
    malloc_growth = summary["malloc"]["growth"]
    lines.append(
        "growth: footprint overall={fp} MiB/s peak_{window}s={fpeak} MiB/s "
        "last_{window}s={ftail} MiB | malloc overall={m} MiB/s last_{window}s={mtail} MiB".format(
            fp=_fmt_rate(footprint_growth["overall_bytes_per_s"]),
            fpeak=_fmt_rate(footprint_growth["peak_window_bytes_per_s"]),
            ftail=_fmt_mib(footprint_growth["last_window_delta_bytes"]),
            m=_fmt_rate(malloc_growth["overall_bytes_per_s"]),
            mtail=_fmt_mib(malloc_growth["last_window_delta_bytes"]),
            window=int(footprint_growth["window_s"]),
        )
    )
    callsites = summary["callsites"]
    lines.append(f"callsites: {len(callsites)} stack groups (site5 grouping; top 10 by last live)")
    for site in callsites[:10]:
        stack = ",".join(site["stack"][:3])
        threads = ", ".join(site["thread_names"][:3]) or "-"
        lines.append(
            "  {live:>10} MiB  {trend:<9}  {stack}  allocs={allocs} frees={frees} "
            "reallocs={reallocs} threads={threads}".format(
                live=_fmt_mib(site["last_live_bytes"]),
                trend=site["trend"],
                stack=stack,
                allocs=site["allocs"],
                frees=site["frees"],
                reallocs=site["reallocs"],
                threads=threads,
            )
        )
    warnings = summary["warnings"]
    lines.append(
        "warnings: lifecycle={lifecycle} max_pressure={pressure} source_rows={sources} "
        "first={first} last={last}".format(
            lifecycle=warnings["lifecycle_count"],
            pressure=warnings["max_pressure_warnings"],
            sources=warnings["source_warning_rows"],
            first=warnings["first_ts"],
            last=warnings["last_ts"],
        )
    )
    staging = summary["staging"]
    lines.append(
        "staging: pending_peak={pending} MiB at_peak_pending={at_pending} MiB "
        "in_flight_at_peak={at_flight} MiB batch_max={batch} MiB limit_hits={hits} "
        "dropped={dropped} failures(metal/cpu/layout)={mf}/{cf}/{lf}".format(
            pending=_fmt_mib(staging["pending_peak_bytes"]),
            at_pending=_fmt_mib(staging["at_peak_pending_bytes"]),
            at_flight=_fmt_mib(staging["at_peak_in_flight_bytes"]),
            batch=_fmt_mib(staging["max_batch_bytes"]),
            hits=staging["staging_limit_hits"],
            dropped=staging["dropped"],
            mf=staging["metal_allocation_failures"],
            cf=staging["cpu_allocation_failures"],
            lf=staging["layout_failures"],
        )
    )
    coverage = summary["coverage"]
    last_coverage = coverage["last"] or {}
    large_ref = coverage["references"].get("malloc_large") or {}
    zone_ref = coverage["references"].get("zone_in_use") or {}
    large_age = large_ref.get("sample_age_s")
    zone_age = zone_ref.get("sample_age_s")
    if large_age is None:
        large_age = large_ref.get("age_s")
    if zone_age is None:
        zone_age = zone_ref.get("age_s")
    lines.append(
        "coverage: samples={samples} tracked={tracked} MiB heap={heap} MiB "
        "zoneInUse={zone} MiB ratio(zone)={zone_ratio} sanity(zone)={sanity} | "
        "legacy mallocLarge={large} MiB ratio={ratio} sanity(legacy)={legacy} "
        "age(mallocLarge)={large_age}s age(zone)={zone_age}s dropped={dropped} phantom={phantom}".format(
            samples=coverage["samples"],
            tracked=_fmt_mib(last_coverage.get("tracked")),
            heap=_fmt_mib(last_coverage.get("tracked_heap")),
            large=_fmt_mib(last_coverage.get("malloc_large")),
            ratio=(f"{coverage['tracked_to_malloc_large']:.3f}"
                   if coverage["tracked_to_malloc_large"] is not None else "n/a"),
            zone=_fmt_mib(last_coverage.get("zone_in_use")),
            zone_ratio=(f"{coverage['tracked_to_zone_in_use']:.3f}"
                        if coverage["tracked_to_zone_in_use"] is not None else "n/a"),
            dropped=last_coverage.get("dropped"),
            phantom=last_coverage.get("phantom"),
            sanity=coverage["sanity_ok"],
            legacy=coverage["sanity_ok_vs_malloc_large"],
            large_age=large_age,
            zone_age=zone_age,
        )
    )
    has_counters = last_coverage.get("free_calls") is not None
    if has_counters:
        lines.append(
            "coverage counters: freeCalls={fc} freeMatched={fm} freeIgnored={fi} freeSkipped={fs} "
            "reallocs={ra} reused={ru} replaced={rp} blocks={bu}/{bl} sites={su}/{sl}".format(
                fc=last_coverage.get("free_calls"),
                fm=last_coverage.get("free_matched"),
                fi=last_coverage.get("free_ignored"),
                fs=last_coverage.get("free_skipped"),
                ra=last_coverage.get("reallocs"),
                ru=last_coverage.get("reused"),
                rp=last_coverage.get("replaced"),
                bu=last_coverage.get("blocks_used"),
                bl=last_coverage.get("blocks_limit"),
                su=last_coverage.get("sites_used"),
                sl=last_coverage.get("sites_limit"),
            )
        )
    stats = summary["stats"]
    if stats["samples"]:
        last_stats = stats["last"]
        lines.append(
            "fps: samples={samples} mean={mean} min={low} max={high} "
            "p95max={p95}ms p99max={p99}ms over50_total={over}".format(
                samples=stats["samples"],
                mean=stats["fps_mean"],
                low=stats["fps_min"],
                high=stats["fps_max"],
                p95=stats["p95_ms_max"],
                p99=stats["p99_ms_max"],
                over=stats["over_50ms_total"],
            )
        )
        lines.append(
            "     last {ts}: fps={fps} p50={p50}ms p95={p95}ms p99={p99}ms "
            "footprint={footprint} MB thermal={thermal}".format(
                ts=last_stats["ts"], fps=last_stats["fps"], p50=last_stats["p50_ms"],
                p95=last_stats["p95_ms"], p99=last_stats["p99_ms"],
                footprint=last_stats["footprint_mb"], thermal=last_stats["thermal"],
            )
        )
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


def _read_summary(path: str) -> Optional[Dict[str, object]]:
    try:
        records = parse_file(path)
    except OSError as error:
        print(f"logan: cannot read {path}: {error}", file=sys.stderr)
        return None
    if not records:
        print(f"logan: no lines in {path}", file=sys.stderr)
        return None
    return summarize(records)


def _run_compare(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="logan compare",
        description="Compare two or more Slashplayed session logs (first is the baseline).",
    )
    parser.add_argument("logs", nargs="+", help="spconsole.log files, read-only")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    args = parser.parse_args(argv)
    if len(args.logs) < 2:
        parser.error("compare needs at least two logs")
    summaries = []
    for path in args.logs:
        summary = _read_summary(path)
        if summary is None:
            return 2
        summaries.append(summary)
    report = compare_sessions(summaries)
    if args.json:
        json.dump(report, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print(render_compare(report))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "compare":
        return _run_compare(arguments[1:])
    parser = argparse.ArgumentParser(
        prog="logan",
        description="Offline footprint, malloc, Metal, callsite, FPS, staging, and coverage triage.",
    )
    parser.add_argument("log", help="spconsole.log or sp-metal-diag.log (read-only)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    parser.add_argument(
        "--max-points",
        type=int,
        default=40,
        help="cap the text malloc series length (0 = every sample; JSON is never capped)",
    )
    args = parser.parse_args(arguments)
    summary = _read_summary(args.log)
    if summary is None:
        return 2
    if args.json:
        json.dump(summary, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print(render_text(summary, args.max_points))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
