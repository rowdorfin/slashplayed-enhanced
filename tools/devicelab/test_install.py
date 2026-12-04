import contextlib
import io
import json
import unittest
from unittest.mock import patch

import devicelab


class InstallTests(unittest.TestCase):
    def run_cli(self, args):
        output = io.StringIO()
        with patch("sys.argv", ["devicelab"] + args), contextlib.redirect_stdout(output), patch("devicelab.subprocess.run") as run:
            devicelab.main()
        return json.loads(output.getvalue()), run

    def test_default_is_dry_run(self):
        result, run = self.run_cli(["install-kit", "--kit", "a kit.zip", "--udid", "id"])
        run.assert_not_called()
        self.assertEqual(result["command"], ["slashplayed-companion", "install", "--kit", "a kit.zip", "--udid", "id"])
        self.assertEqual(result["mode"], "dry-run")

    def test_explicit_execute(self):
        result, run = self.run_cli(["install-kit", "--kit", "kit.zip", "--apple-id", "user", "--execute"])
        run.assert_called_once_with(["slashplayed-companion", "install", "--kit", "kit.zip", "--apple-id", "user"], check=True)
        self.assertEqual(result["mode"], "executed")


if __name__ == "__main__":
    unittest.main()
