import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from offline import compare_configs, diagnostic, ingest, load_metrics


class OfflineTests(unittest.TestCase):
    def test_synthetic_reports_and_missing_fields(self):
        fixture = Path(__file__).parent / 'fixtures'
        crash = diagnostic(fixture / 'synthetic-crash.ips')
        self.assertEqual(crash['exception_type'], 'EXC_BAD_ACCESS')
        self.assertEqual(crash['memory_limit'], 'campo desconhecido')
        jetsam = diagnostic(fixture / 'synthetic-JetsamEvent.ips')
        self.assertEqual(jetsam['maximum_reported_process_footprint_bytes'], 1638400)
        self.assertEqual(jetsam['peak_over_time'], 'campo desconhecido')

    def test_ingest_no_overwrite_or_source_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'incoming'
            src.mkdir()
            (src / 'manifest.json').write_text(json.dumps({'device': 'd', 'commit': 'c', 'session': 's', 'config': 'low'}))
            (src / 'syslog.txt').write_text('synthetic')
            (src / 'JetsamEvent.ips').write_text('{}')
            result = ingest(src, root / 'out')
            dest = Path(result['session'])
            self.assertTrue((dest / 'logs/syslog.txt').exists())
            self.assertTrue((dest / 'jetsam/JetsamEvent.ips').exists())
            with self.assertRaises(FileExistsError):
                ingest(src, root / 'out')
            self.assertEqual((src / 'syslog.txt').read_text(), 'synthetic')

    def test_compare_missing_null_and_numeric_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = [Path(tmp) / p for p in ('a', 'b')]
            for i, directory in enumerate(dirs):
                directory.mkdir()
                (directory / 'manifest.json').write_text(json.dumps({'config': {'preset': str(i)}}))
                (directory / 'metrics.json').write_text(json.dumps({'fps': 20 + i, **({'new': None} if i else {})}))
            result = compare_configs(*dirs)
            self.assertEqual(result['metric_changes']['fps']['delta'], 1)
            self.assertFalse(result['metric_changes']['new']['before_present'])
            self.assertIsNone(result['metric_changes']['new']['after'])

    def test_logan_call_mock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / 'syslog.txt').write_text('synthetic')
            with patch('offline.subprocess.run') as run:
                run.return_value.stdout = '{"fps": 25}'
                metrics, source = load_metrics(path)
            self.assertEqual(metrics['fps'], 25)
            self.assertTrue(source.endswith('syslog.txt'))
            run.assert_called_once()


if __name__ == '__main__':
    unittest.main()
