import pathlib
import subprocess
import tempfile
import unittest


class EligibilityEdges(unittest.TestCase):
    def test_host_regressions(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        metal = root / 'shims/metal'
        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / 'edges'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', str(metal),
                            str(pathlib.Path(__file__).with_suffix('.c')), str(metal / 'spbceligibility.c'),
                            str(metal / 'spbclayout.c'), str(metal / 'spbcdecode.c'), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)
