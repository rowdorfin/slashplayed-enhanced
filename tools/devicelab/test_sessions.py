import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from adapters import MockAdapter
from sessions import collect_session, session_path


class SessionTests(unittest.TestCase):
    def test_mock_collection_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            args = (MockAdapter({}), directory, "device", "abc123", "session1")
            path = asyncio.run(collect_session(*args))
            self.assertEqual(json.loads((path / "manifest.json").read_text())["status"], "collected")
            for name in ("syslog.txt", "crash/mock.ips", "jetsam/mock.ips"):
                self.assertTrue((path / name).is_file())
            with self.assertRaises(FileExistsError):
                asyncio.run(collect_session(*args))

    def test_rejects_traversal(self):
        with self.assertRaises(ValueError):
            session_path(".", "../device", "abc", "s")

    def test_failure_is_recorded(self):
        class Failure:
            async def collect(self, *args): raise RuntimeError("failure")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                asyncio.run(collect_session(Failure(), directory, "device", "abc", "s"))
            manifest = Path(directory) / "sessions/device/abc/s/manifest.json"
            self.assertEqual(json.loads(manifest.read_text())["status"], "failed")


if __name__ == "__main__":
    unittest.main()
