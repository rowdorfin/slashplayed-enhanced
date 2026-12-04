import unittest
import hostbench


class HostBenchTests(unittest.TestCase):
    def test_fixture_is_deterministic(self):
        self.assertEqual(hostbench.fixtures(), hostbench.fixtures())
        self.assertNotEqual(hostbench.fixtures(seed=1), hostbench.fixtures(seed=2))

    def test_sizes_and_missing_compiler(self):
        result = hostbench.run(8, 1, 'nonexistent-hostbench-compiler')
        for name, size in [('bc1', 32), ('bc2', 64), ('bc3', 64)]:
            self.assertEqual(result['results'][name]['input_bytes'], size)
            self.assertEqual(result['results'][name]['output_bytes'], 256)
        self.assertEqual(result['results']['simulated_copy']['bytes_per_copy'], 256)
        self.assertEqual(result['results']['astc']['status'], 'unavailable')

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            hostbench.run(7)


if __name__ == '__main__':
    unittest.main()
