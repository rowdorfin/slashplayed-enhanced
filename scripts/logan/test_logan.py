#!/usr/bin/env python3
"""Tests for the first logan slice, on a small synthetic Ventobravo-like log.

Nothing here is a captured device log: the fixture is written from our own
format knowledge so the parser and the arithmetic are checked without shipping
Blizzard output or credentials.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import logan  # noqa: E402

FIXTURE = """\
09:00:00 [sp:AppKit] lifecycle: app did become active | footprint 7 MB (peak 7), 4088 MB left | thermal nominal
09:00:00 SP_A16_PROFILE session build=deadbeef profile=native textureBackend=bc-fallback real={hw.machine=iPad15,7 device="Apple A16 GPU"} effective={BC=0}
09:00:01 SP_MEM phys_footprint=104857600 resident_size=52428800 internal=50331648 compressed=0 deviceCurrentAllocatedSize=1048576 metalTracked=0
09:00:02 SP_MALLOC inUse=50331648 allocated=52428800 blocks=1000
09:00:03 SP_ALLOC_BIG bytes=33554432 tid=42 elapsedMs=10 kind=heap site=abc stack=guest+0x2cc854c,guest+0x1159c44
09:00:04 SP_ALLOC_TOP reason=rate rank=live site=abc stack=guest+0x2cc854c,guest+0x1159c44 live=20971520 blocks=2 peak=20971520 peakBlocks=2 total=20971520 allocs=2 frees=0 reallocBytes=0 reallocs=0 meanLifetimeUs=0 firstTid=42 firstName="-" lastTid=42 lastName="TACT Task Thread" delta=20971520
09:00:05 SP_BC_FALLBACK summary textures=2 textureLive=2 textureLiveBytes=1048576 formats=130=2, compressed=1048576 decoded=4194304 stagingPeakBytes=8388608 pendingUploads=0 pendingBytes=0 inFlightUploads=0 inFlightBytes=0 dropped=0
09:00:06 [sp:AppKit] stats: 30.0 fps, worst 54 ms, 3 over 50 ms | gpu 90% (29.9 ms/frame, 14688 buffers) | cpu 62% (56 threads: ? 19%) | footprint 100 MB (peak 120), 900 MB left | thermal nominal | vmResident=1 vmInternal=2 vmCompressed=3 | p50Ms=34 p95Ms=37 p99Ms=42 over33Ms=568
09:00:07 SP_MEM phys_footprint=629145600 resident_size=200000000 internal=100000000 compressed=400000000 deviceCurrentAllocatedSize=300000000 metalTracked=200000000
09:00:08 SP_MALLOC inUse=314572800 allocated=335544320 blocks=1200
09:00:09 SP_MALLOC inUse=419430400 allocated=440401920 blocks=1400
09:00:09 SP_ALLOC_TOP reason=rate rank=live site=def stack=guest+0x2cc854c,guest+0x1159c44 live=10485760 blocks=1 peak=10485760 peakBlocks=1 total=10485760 allocs=3 frees=1 reallocBytes=0 reallocs=0 meanLifetimeUs=0 firstTid=42 firstName="-" lastTid=42 lastName="TACT Task Thread" delta=10485760
09:00:09 SP_ALLOC_TOP reason=rate rank=live site=ccc stack=guest+0x2cc854c,guest+0x9999999 live=4194304 blocks=1 peak=4194304 peakBlocks=1 total=4194304 allocs=1 frees=0 reallocBytes=0 reallocs=0 meanLifetimeUs=0 firstTid=42 firstName="-" lastTid=42 lastName="ThreadPool Low 0" delta=4194304
09:00:09 SP_ALLOC_TOP reason=rate rank=live site=ddd stack=guest+0x2cc854c,guest+0x7777777 live=4194304 blocks=1 peak=4194304 peakBlocks=1 total=4194304 allocs=1 frees=0 reallocBytes=0 reallocs=0 meanLifetimeUs=0 firstTid=42 firstName="-" lastTid=42 lastName="Disk Queue 0" delta=4194304
09:00:10 SP_MEM phys_footprint=419430400 resident_size=180000000 internal=90000000 compressed=300000000 deviceCurrentAllocatedSize=250000000 metalTracked=150000000
09:00:11 [sp:AppKit] lifecycle: MEMORY WARNING | footprint 400 MB (peak 600), 600 MB left | thermal nominal
09:00:11 [sp:AppKit] SP_MEM_PRESSURE source=UIKit level=warn warnings=1 phys_footprint=419430400
09:00:11 SP_ALLOC_TOP reason=warning rank=live site=ccc stack=guest+0x2cc854c,guest+0x9999999 live=16777216 blocks=1 peak=16777216 peakBlocks=1 total=16777216 allocs=2 frees=0 reallocBytes=0 reallocs=0 meanLifetimeUs=0 firstTid=42 firstName="-" lastTid=42 lastName="ThreadPool Low 0" delta=12582912
09:00:11 SP_ALLOC_TOP reason=warning rank=live site=ddd stack=guest+0x2cc854c,guest+0x7777777 live=0 blocks=0 peak=4194304 peakBlocks=1 total=4194304 allocs=1 frees=1 reallocBytes=0 reallocs=0 meanLifetimeUs=100 firstTid=42 firstName="-" lastTid=42 lastName="Disk Queue 0" delta=-4194304
09:00:12 SP_MEM phys_footprint=838860800 resident_size=250000000 internal=100000000 compressed=500000000 deviceCurrentAllocatedSize=400000000 metalTracked=300000000
"""


def fixture_path() -> str:
    handle = tempfile.NamedTemporaryFile("w", suffix="-spconsole.log", delete=False, encoding="utf-8")
    with handle:
        handle.write(FIXTURE)
    return handle.name


class ParseTests(unittest.TestCase):
    def test_quoted_value_with_spaces(self) -> None:
        kv = logan.parse_kv('firstName="TACT Task Thread" lastName="-" site=abc')
        self.assertEqual(kv["firstName"], "TACT Task Thread")
        self.assertEqual(kv["lastName"], "-")
        self.assertEqual(kv["site"], "abc")

    def test_value_containing_equals_stays_whole(self) -> None:
        kv = logan.parse_kv("formats=130=899,132=143, compressed=152023056")
        self.assertEqual(kv["formats"], "130=899,132=143,")
        self.assertEqual(kv["compressed"], "152023056")

    def test_subsystem_and_tag(self) -> None:
        records = logan.parse_lines(
            ["09:00:06 [sp:AppKit] stats: 30.0 fps, worst 54 ms", "SP_MALLOC inUse=1 blocks=2"],
            source="memory",
        )
        self.assertEqual(records[0].subsystem, "sp:AppKit")
        self.assertEqual(records[0].tag, "stats")
        self.assertEqual(records[0].ts, 9 * 3600 + 6)
        self.assertIsNone(records[1].ts)
        self.assertEqual(records[1].tag, "SP_MALLOC")

    def test_blank_lines_are_skipped(self) -> None:
        self.assertEqual(logan.parse_lines(["", "  ", "\n"]), [])


class SummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = fixture_path()
        self.records = logan.parse_file(self.path)

    def tearDown(self) -> None:
        os.unlink(self.path)

    def test_window(self) -> None:
        summary = logan.summarize(self.records)
        self.assertEqual(summary["window"]["start"], "09:00:00")
        self.assertEqual(summary["window"]["end"], "09:00:12")
        self.assertEqual(summary["window"]["duration_s"], 12.0)

    def test_footprint_peak_uses_exact_sp_mem(self) -> None:
        summary = logan.summarize(self.records)
        self.assertEqual(summary["footprint"]["samples"], 4)
        self.assertEqual(summary["footprint"]["peak_bytes"], 838860800)
        self.assertEqual(summary["footprint"]["peak_ts"], "09:00:12")
        self.assertEqual(summary["footprint"]["first_bytes"], 104857600)
        self.assertEqual(summary["footprint"]["last_bytes"], 838860800)

    def test_malloc_series_is_chronological(self) -> None:
        summary = logan.summarize(self.records)
        points = summary["malloc_series"]
        self.assertEqual([point["ts_text"] for point in points], ["09:00:02", "09:00:08", "09:00:09"])
        self.assertEqual(summary["malloc"]["first_in_use_bytes"], 50331648)
        self.assertEqual(summary["malloc"]["last_in_use_bytes"], 419430400)
        self.assertEqual(summary["malloc"]["peak_in_use_bytes"], 419430400)
        self.assertEqual(summary["malloc"]["last_blocks"], 1400)

    def test_metal_peaks_and_texture_summary(self) -> None:
        summary = logan.summarize(self.records)
        metal = summary["metal"]
        self.assertEqual(metal["samples"], 4)
        self.assertEqual(metal["peak_device_current_allocated_bytes"], 400000000)
        self.assertEqual(metal["peak_device_current_allocated_ts"], "09:00:12")
        self.assertEqual(metal["peak_metal_tracked_bytes"], 300000000)
        self.assertEqual(metal["last_device_current_allocated_bytes"], 400000000)
        self.assertEqual(metal["summary_samples"], 1)
        self.assertEqual(metal["max_texture_live_bytes"], 1048576)
        self.assertEqual(metal["max_staging_peak_bytes"], 8388608)
        self.assertEqual(metal["last_textures_created"], 2)

    def test_stats_footprint_is_the_fallback_only(self) -> None:
        stats_only = [record for record in self.records if record.tag == "stats"]
        summary = logan.summarize(stats_only)
        self.assertEqual(summary["footprint"]["samples"], 1)
        self.assertEqual(summary["footprint"]["peak_bytes"], 100 * logan.MIB)

    def test_callsites_group_by_stack_and_classify_trend(self) -> None:
        summary = logan.summarize(self.records)
        sites = {site["stack"][1]: site for site in summary["callsites"]}
        released = sites["guest+0x1159c44"]
        self.assertEqual(released["site_hashes"], ["abc", "def"])
        self.assertEqual(released["first_live_bytes"], 20971520)
        self.assertEqual(released["last_live_bytes"], 10485760)
        self.assertEqual(released["allocs"], 5)
        self.assertEqual(released["frees"], 1)
        self.assertEqual(released["trend"], "declined")
        self.assertIn("TACT Task Thread", released["thread_names"])
        self.assertEqual(sites["guest+0x9999999"]["trend"], "growing")
        self.assertEqual(sites["guest+0x7777777"]["trend"], "transient")

    def test_growth_uses_wall_clock(self) -> None:
        summary = logan.summarize(self.records)
        overall = summary["footprint"]["growth"]["overall_bytes_per_s"]
        self.assertAlmostEqual(overall, (838860800 - 104857600) / 11, delta=1)
        self.assertEqual(summary["footprint"]["growth"]["window_s"], 30.0)
        self.assertEqual(summary["footprint"]["growth"]["last_window_delta_bytes"], 734003200)

    def test_stats_and_frame_times(self) -> None:
        summary = logan.summarize(self.records)
        stats = summary["stats"]
        self.assertEqual(stats["samples"], 1)
        self.assertEqual(stats["fps_mean"], 30.0)
        self.assertEqual(stats["p95_ms_max"], 37)
        self.assertEqual(stats["p99_ms_max"], 42)
        self.assertEqual(stats["over_50ms_total"], 3)
        self.assertEqual(stats["last"]["p50_ms"], 34)
        self.assertEqual(stats["last"]["thermal"], "nominal")

    def test_memory_warnings(self) -> None:
        summary = logan.summarize(self.records)
        warnings = summary["warnings"]
        self.assertEqual(warnings["lifecycle_count"], 1)
        self.assertEqual(warnings["max_pressure_warnings"], 1)
        self.assertEqual(warnings["first_ts"], "09:00:11")
        self.assertEqual(warnings["lifecycle"][0]["footprint_mb"], 400)

    def test_warning_and_alloc_big_are_parsed(self) -> None:
        warnings = [record for record in self.records if "MEMORY WARNING" in record.raw]
        big = [record for record in self.records if record.tag == "SP_ALLOC_BIG"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(big[0].kv["bytes"], "33554432")
        self.assertEqual(big[0].kv["site"], "abc")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = fixture_path()

    def tearDown(self) -> None:
        os.unlink(self.path)

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, os.path.join(HERE, "logan.py"), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_text_output(self) -> None:
        result = self.run_cli(self.path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("peak=800.0 MiB (838860800 bytes) at 09:00:12", result.stdout)
        self.assertIn("callsites:", result.stdout)
        self.assertIn("fps: samples=1", result.stdout)
        self.assertIn("malloc series", result.stdout)

    def test_json_output(self) -> None:
        result = self.run_cli(self.path, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema"], "sp-logan/1")
        self.assertEqual(payload["footprint"]["peak_bytes"], 838860800)
        self.assertEqual(len(payload["malloc_series"]), 3)
        self.assertEqual(len(payload["callsites"]), 3)
        self.assertEqual(payload["warnings"]["lifecycle_count"], 1)

    def test_missing_file_exits_two(self) -> None:
        result = self.run_cli(os.path.join(HERE, "does-not-exist.log"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot read", result.stderr)


if __name__ == "__main__":
    unittest.main()
