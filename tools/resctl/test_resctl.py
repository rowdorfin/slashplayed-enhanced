import unittest
from resctl import Controller, from_logan, replay


class ControllerTests(unittest.TestCase):
    def test_light_and_heavy_bounds(self):
        self.assertEqual(replay([20] * 1000)['scale_changes'], 0)
        result = replay([45] * 2000)
        self.assertEqual(result['final_scale'], 0.5)
        self.assertEqual(result['scale_changes'], 10)

    def test_spike_recovers_slowly(self):
        c = Controller()
        self.assertEqual(c.update(120), 0.95)
        for _ in range(179):
            c.update(20)
        self.assertEqual(c.world_scale, 0.95)
        for _ in range(30):
            c.update(20)
        self.assertEqual(c.world_scale, 1.0)

    def test_step_and_hysteresis(self):
        result = replay([20] * 200 + [45] * 300 + [20] * 1000)
        self.assertGreater(result['scale_changes'], 1)
        self.assertEqual(result['final_scale'], 1.0)
        self.assertEqual(replay([33, 35] * 1000)['scale_changes'], 0)

    def test_invalid_and_log_reconstruction(self):
        with self.assertRaises(ValueError):
            Controller().update(float('nan'))
        frames = from_logan({'stats': {'series': [{'fps': 30, 'p50_ms': 30, 'p95_ms': 45, 'p99_ms': 90}]}})
        self.assertEqual(len(frames), 900)
        self.assertEqual(set(frames), {30, 45, 90})


if __name__ == '__main__':
    unittest.main()
