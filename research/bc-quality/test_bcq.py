"""Unit tests for the offline BC1 baseline harness."""

import math
import unittest

import bcq


class PackingTests(unittest.TestCase):
    def test_rgb565_roundtrip_is_bounded(self):
        for value in (0, 1, 7, 31, 63, 127, 128, 200, 254, 255):
            packed = bcq.pack565((value, value, value))
            r, g, b = bcq.unpack565(packed)
            self.assertLessEqual(abs(r - value), 8)
            self.assertLessEqual(abs(g - value), 4)
            self.assertLessEqual(abs(b - value), 8)

    def test_palette_modes(self):
        four = bcq.palette(0xFFFF, 0x0000, False)
        self.assertEqual(len(four), 4)
        self.assertTrue(all(entry[3] == 255 for entry in four))
        punch = bcq.palette(0x0000, 0xFFFF, True)
        self.assertEqual(punch[3], (0, 0, 0, 0))
        self.assertEqual(punch[2][:3], (127, 127, 127))


class BlockTests(unittest.TestCase):
    def test_solid_block_is_close(self):
        block = [(90, 140, 200, 255)] * 16
        decoded = bcq.decode_block(bcq.encode_block(block))
        for texel in decoded:
            for channel in range(3):
                self.assertLessEqual(abs(texel[channel] - block[0][channel]), 8)
            self.assertEqual(texel[3], 255)

    def test_binary_mask_alpha_is_exact(self):
        block = [(40, 120, 60, 255 if i % 2 else 0) for i in range(16)]
        decoded = bcq.decode_block(bcq.encode_block(block))
        for source, result in zip(block, decoded):
            self.assertEqual(source[3], result[3])

    def test_all_transparent_block(self):
        decoded = bcq.decode_block(bcq.encode_block([(1, 2, 3, 0)] * 16))
        self.assertTrue(all(texel[3] == 0 for texel in decoded))

    def test_block_size_is_fixed(self):
        self.assertEqual(len(bcq.encode_block([(0, 0, 0, 255)] * 16)), 8)
        with self.assertRaises(ValueError):
            bcq.encode_block([(0, 0, 0, 255)] * 15)


class ImageTests(unittest.TestCase):
    def test_fixtures_are_deterministic(self):
        first = bcq.fixtures(64)
        second = bcq.fixtures(64)
        self.assertEqual(set(first), {"gradient", "grid", "foliage", "text"})
        for name in first:
            self.assertEqual(first[name], second[name])
            self.assertEqual(len(first[name]), 64 * 64 * 4)

    def test_alpha_extremes_per_fixture(self):
        images = bcq.fixtures(64)
        self.assertTrue(all(images["gradient"][i] == 255 for i in range(3, len(images["gradient"]), 4)))
        self.assertTrue(all(images["grid"][i] == 255 for i in range(3, len(images["grid"]), 4)))
        foliage = images["foliage"]
        self.assertIn(0, foliage[3::4])
        self.assertIn(255, foliage[3::4])
        text = images["text"]
        self.assertTrue({0, 85, 170, 255}.issubset(set(text[3::4])))

    def test_encode_decode_dimensions(self):
        rgba = bytearray([10, 20, 30, 255]) * (64 * 64)
        encoded = bcq.encode_image(rgba, 64, 64)
        self.assertEqual(len(encoded), 64 * 64 // 16 * 8)
        decoded = bcq.decode_image(encoded, 64, 64)
        self.assertEqual(len(decoded), len(rgba))
        with self.assertRaises(ValueError):
            bcq.encode_image(rgba, 63, 64)


class MetricTests(unittest.TestCase):
    def test_identical_images_are_infinite(self):
        rgba = bytes([0, 0, 0, 0]) * 4
        result = bcq.metrics(rgba, rgba, 2, 2)
        self.assertEqual(result["rgb_psnr"], math.inf)
        self.assertEqual(result["alpha_psnr"], math.inf)
        self.assertEqual(result["rgb_max"], 0)
        self.assertEqual(result["alpha_max"], 0)
        # The image is smaller than one 8x8 SSIM window, so no window is
        # scored; NaN is the explicit "not enough texels" value.
        self.assertTrue(math.isnan(result["rgb_ssim"]))

    def test_ssim_identical_and_degraded(self):
        size = 16
        rgba = bytearray(size * size * 4)
        for i in range(size * size):
            rgba[i * 4:i * 4 + 4] = bytes([80, 120, 160, 255])
        self.assertAlmostEqual(
            bcq.metrics(rgba, rgba, size, size)["rgb_ssim"], 1.0, places=6)
        noisy = bytearray(rgba)
        for i in range(0, len(noisy), 4):
            noisy[i] = (noisy[i] + 60) % 256
        degraded = bcq.metrics(rgba, noisy, size, size)
        self.assertLess(degraded["rgb_ssim"], 1.0)
        self.assertGreater(degraded["rgb_ssim"], 0.0)

    def test_known_error(self):
        reference = bytes([0, 0, 0, 255]) * 4
        decoded = bytes([10, 0, 0, 255]) * 4
        result = bcq.metrics(reference, decoded, 2, 2)
        expected = 10 * math.log10(255.0 * 255.0 / (100.0 / 3))
        self.assertAlmostEqual(result["rgb_psnr"], expected, places=6)
        self.assertEqual(result["rgb_max"], 10)

    def test_visible_rgb_only(self):
        reference = bytes([0, 0, 0, 0]) * 4
        decoded = bytes([255, 255, 255, 0]) * 4
        result = bcq.metrics(reference, decoded, 2, 2)
        self.assertEqual(result["rgb_psnr"], math.inf)

    def test_evaluate_reports_four_blocks(self):
        rows = bcq.evaluate(64)
        self.assertEqual([row["fixture"] for row in rows], ["gradient", "grid", "foliage", "text"])
        for row in rows:
            self.assertEqual(row["bpp"], 4.0)
            self.assertEqual(row["blocks"], 256)
            self.assertGreater(row["mps"], 0)


if __name__ == "__main__":
    unittest.main()
