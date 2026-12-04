import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import devicelab


class DeviceLabTests(unittest.TestCase):
    def test_identify_uses_backend_and_preserves_missing(self):
        backend = devicelab.MockBackend({"identifier": "mock-1", "model": "iPad"})
        self.assertEqual(devicelab.identify(backend), {
            "identifier": "mock-1", "model": "iPad", "ios_version": None})

    def test_compare_distinguishes_missing_and_null(self):
        self.assertEqual(devicelab.compare({"gone": None, "same": 1, "x": 1},
                                          {"new": None, "same": 1, "x": 2}), {
            "gone": {"kind": "removed", "before": None},
            "new": {"kind": "added", "after": None},
            "x": {"kind": "changed", "before": 1, "after": 2}})

    def test_cli_identify_mock_marks_hardware_unvalidated(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "device.json"
            fixture.write_text('{"model":"iPad"}', encoding="utf-8")
            output = io.StringIO()
            with patch("sys.argv", ["devicelab", "identify-mock", str(fixture)]), contextlib.redirect_stdout(output):
                devicelab.main()
            result = json.loads(output.getvalue())
            self.assertEqual(result["hardware_validation"], "not validated")
            self.assertEqual(result["device"]["model"], "iPad")

    def test_rejects_non_object(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "bad.json"
            fixture.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                devicelab.read_object(fixture)


if __name__ == "__main__":
    unittest.main()
