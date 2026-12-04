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


class BC23Tests(unittest.TestCase):
    def test_bc2_alpha_is_exact(self):
        levels = [0, 17, 34, 51, 68, 85, 102, 119, 136, 153, 170, 187, 204, 221, 238, 255]
        block = [(20, 40, 60, levels[i]) for i in range(16)]
        packed = bcq.encode_bc2_block(block)
        self.assertEqual(len(packed), 16)
        self.assertEqual(bcq.decode_bc2_alpha(packed), levels)

    def test_bc3_alpha_is_within_quantization(self):
        levels = [0, 8, 17, 33, 64, 95, 128, 160, 192, 224, 255] * 2
        block = [(10, 20, 30, levels[i]) for i in range(16)]
        packed = bcq.encode_bc3_block(block)
        self.assertEqual(len(packed), 16)
        decoded = bcq.decode_bc3_alpha(packed)
        for source, result in zip(levels, decoded):
            # Eight levels across the block's own range: worst case is about
            # half the 255/7 step, so 18 is the honest bound for a full ramp.
            self.assertLessEqual(abs(source - result), 18)

    def test_bc23_colour_equals_bc1_half(self):
        rgba = bcq.fixtures(32)["gradient"]
        bc2 = bcq.encode_bc2_image(rgba, 32, 32)
        bc3 = bcq.encode_bc3_image(rgba, 32, 32)
        colour = b"".join(bc2[i + 8:i + 16] for i in range(0, len(bc2), 16))
        self.assertEqual(colour, b"".join(bc3[i + 8:i + 16] for i in range(0, len(bc3), 16)))
        expected = bcq.decode_image(colour, 32, 32)
        for image in (bcq.decode_bc2_image(bc2, 32, 32), bcq.decode_bc3_image(bc3, 32, 32)):
            for i in range(0, len(expected), 4):
                self.assertEqual(image[i:i + 3], expected[i:i + 3])

    @staticmethod
    def _handmade_colour(c0, c1, indices):
        bits = 0
        for i, index in enumerate(indices):
            bits |= index << (2 * i)
        return bytes([c0 & 0xFF, c0 >> 8, c1 & 0xFF, c1 >> 8]) + bits.to_bytes(4, "little")

    def test_c0_below_c1_needs_the_per_block_fix(self):
        c0, c1 = 0x001F, 0xF800  # c0 < c1: BC1 would choose three-colour mode
        colour = self._handmade_colour(c0, c1, [0, 1, 2, 3] * 4)
        block = bytes([0xFF] * 8) + colour  # BC2 alpha = 255 for every texel
        reference = bcq.decode_bc2_image(block, 4, 4)
        raw = bcq.decode_image(colour, 4, 4)
        fixed = bcq.decode_image(bcq.fix_bc1_color_block(colour), 4, 4)
        self.assertNotEqual([tuple(raw[i:i + 3]) for i in range(0, 64, 4)],
                            [tuple(reference[i:i + 3]) for i in range(0, 64, 4)])
        for i in range(0, 64, 4):
            self.assertEqual(fixed[i:i + 3], reference[i:i + 3])
            self.assertEqual(fixed[i + 3], 255)

    def test_c0_equals_c1_needs_the_per_block_fix(self):
        colour = self._handmade_colour(0x1234, 0x1234, [0, 1, 2, 3] * 4)
        block = bytes([0xFF] * 8) + colour
        reference = bcq.decode_bc2_image(block, 4, 4)
        raw = bcq.decode_image(colour, 4, 4)
        fixed = bcq.decode_image(bcq.fix_bc1_color_block(colour), 4, 4)
        self.assertEqual(raw[15], 0)  # texel 3 has index 3: transparent in BC1 punch-through
        for i in range(0, 64, 4):
            self.assertEqual(fixed[i:i + 3], reference[i:i + 3])
            self.assertEqual(fixed[i + 3], 255)

    def test_bc3_uses_the_same_colour_half_fix(self):
        colour = self._handmade_colour(0x001F, 0xF800, [0, 1, 2, 3] * 4)
        block = bytes([255, 255, 0, 0, 0, 0, 0, 0]) + colour  # a0 == a1 == 255
        reference = bcq.decode_bc3_image(block, 4, 4)
        fixed = bcq.decode_image(bcq.fix_bc1_color_block(colour), 4, 4)
        for i in range(0, 64, 4):
            self.assertEqual(fixed[i:i + 3], reference[i:i + 3])
            self.assertEqual(fixed[i + 3], 255)

    def test_demote_path_handles_both_problematic_endpoints(self):
        cases = [
            (0x001F, 0xF800),  # c0 < c1
            (0x1234, 0x1234),  # c0 == c1
        ]
        for c0, c1 in cases:
            colour = self._handmade_colour(c0, c1, [0, 1, 2, 3] * 4)
            block = bytes([0xFF] * 8) + colour  # BC2 opaque
            reference = bcq.decode_bc2_image(block, 4, 4)
            demoted = bcq.demote_blocks(block, 2, reference, 4, 4)
            decoded = bcq.decode_image(demoted, 4, 4)
            for i in range(0, 64, 4):
                self.assertEqual(decoded[i:i + 3], reference[i:i + 3])
                self.assertEqual(decoded[i + 3], 255)

    def test_opaque_demotion_is_byte_exact(self):
        rgba = bcq.fixtures(64)["gradient"]
        self.assertEqual(bcq.alpha_class(rgba), "opaque")
        blocks = bcq.encode_bc3_image(rgba, 64, 64)
        reference = bcq.decode_bc3_image(blocks, 64, 64)
        demoted = bcq.demote_blocks(blocks, 3, reference, 64, 64)
        self.assertEqual(len(demoted), len(blocks) // 2)
        self.assertEqual(bcq.decode_image(demoted, 64, 64), reference)

    def test_binary_demotion_keeps_alpha(self):
        rgba = bcq.fixtures(64)["foliage"]
        self.assertEqual(bcq.alpha_class(rgba), "binary")
        blocks = bcq.encode_bc2_image(rgba, 64, 64)
        reference = bcq.decode_bc2_image(blocks, 64, 64)
        demoted = bcq.decode_image(bcq.demote_blocks(blocks, 2, reference, 64, 64), 64, 64)
        self.assertEqual(list(demoted[3::4]), list(reference[3::4]))

    def test_graded_alpha_is_not_eligible(self):
        rgba = bcq.fixtures(64)["text"]
        self.assertEqual(bcq.alpha_class(rgba), "graded")
        rows = {row["fixture"]: row for row in bcq.evaluate_bc23(64)
                if row["format"] == "BC1 demote" and row["kind"] == 3}
        self.assertEqual(rows["text"]["status"], "rejected")
        self.assertEqual(rows["text"]["reason"], "graded alpha")

    def test_bc23_rows_and_costs(self):
        rows = bcq.evaluate_bc23(64)
        self.assertEqual(len(rows), 24)
        for row in rows:
            if row["format"] == "BC1 demote":
                self.assertEqual(row["bpp"], 4)
                self.assertEqual(row["bytes"], 2048)
                self.assertEqual(row["saved"], 2048)
            elif row["format"] == "ABGR4":
                self.assertEqual(row["bpp"], 16)
                self.assertEqual(row["bytes"], 8192)
            else:
                self.assertEqual(row["bpp"], 8)
                self.assertEqual(row["bytes"], 4096)

    def test_abgr4_roundtrip_is_bounded(self):
        rgba = bytes([0, 17, 34, 51] * 4)
        decoded = bcq.decode_abgr4(bcq.abgr4_image(rgba))
        for source, result in zip(rgba, decoded):
            self.assertLessEqual(abs(source - result), 8)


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
