import unittest
import upscale


class UpscaleTests(unittest.TestCase):
    def test_fixtures_deterministic(self):
        self.assertEqual(upscale.fixtures(), upscale.fixtures())
        self.assertEqual(len(upscale.fixtures()), 6)

    def test_constant_preserved(self):
        for method in ('nearest', 'bilinear', 'bicubic', 'lanczos3'):
            self.assertEqual(upscale.resize([80]*16, 4, 4, 8, 8, method), [80]*64)
        self.assertEqual(upscale.sharpen([80]*64, 8, .5), [80]*64)

    def test_metrics_identical(self):
        image = upscale.fixtures()['diagonal']
        metrics = upscale.measure(image, image, 32)
        self.assertEqual(metrics['ssim'], 1.0)
        self.assertEqual(metrics['halo_error'], 0)


if __name__ == '__main__':
    unittest.main()
