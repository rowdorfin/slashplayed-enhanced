#!/usr/bin/env python3
"""Offline BC1 quality baseline for synthetic textures.

This is the first step of the BC2/BC3 study: it establishes a reproducible
BC1 reference on small, generated images before any candidate format is
compared.  It is pure Python (stdlib only), so it runs on the Windows and WSL
hosts without a Metal toolchain or game data.

The encoder is deliberately simple, matching the scope agreed for this step:
per-block min/max RGB endpoints quantized to RGB565, nearest-palette indices,
and BC1 punch-through when a block contains texels below alpha 128.  It is a
baseline, not a production encoder.

Usage:
    python3 research/bc-quality/bcq.py [--size 64] [--json]
    python3 research/bc-quality/bcq.py --bc23 [--json]

The default mode is the BC1 baseline.  --bc23 compares BC2/BC3 references
with the BC1-demotion candidate and the ABGR4 16-bpp baseline.
"""

from __future__ import annotations

import argparse
import json
import math
import time

SIZE = 64


def _quantize(value: int, bits: int) -> int:
    top = (1 << bits) - 1
    return (value * top + 127) // 255


def _expand(value: int, bits: int) -> int:
    top = (1 << bits) - 1
    return (value * 255 + top // 2) // top


def pack565(rgb: tuple[int, int, int]) -> int:
    r, g, b = rgb
    return (_quantize(r, 5) << 11) | (_quantize(g, 6) << 5) | _quantize(b, 5)


def unpack565(value: int) -> tuple[int, int, int]:
    return (
        _expand((value >> 11) & 31, 5),
        _expand((value >> 5) & 63, 6),
        _expand(value & 31, 5),
    )


def palette(c0: int, c1: int, punch: bool) -> list[tuple[int, int, int, int]]:
    """The four BC1 palette entries, matching the hardware decoder."""
    a = unpack565(c0)
    b = unpack565(c1)
    if punch:
        middle = tuple((x + y) // 2 for x, y in zip(a, b))
        return [(*a, 255), (*b, 255), (*middle, 255), (0, 0, 0, 0)]
    third = tuple((2 * x + y) // 3 for x, y in zip(a, b))
    fourth = tuple((x + 2 * y) // 3 for x, y in zip(a, b))
    return [(*a, 255), (*b, 255), (*third, 255), (*fourth, 255)]


def _nearest(color: tuple[int, int, int, int], entries: list[tuple[int, int, int, int]],
             count: int) -> tuple[int, int]:
    best = 0
    best_error = None
    for i in range(count):
        entry = entries[i]
        error = sum((color[c] - entry[c]) ** 2 for c in range(3))
        if best_error is None or error < best_error:
            best, best_error = i, error
    return best, best_error or 0


def encode_block(texels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode one 4x4 block (16 RGBA tuples) as 8 BC1 bytes."""
    if len(texels) != 16:
        raise ValueError("a BC1 block needs 16 texels")
    punch = any(texel[3] < 128 for texel in texels)
    opaque = [texel for texel in texels if texel[3] >= 128] if punch else texels
    if not opaque:
        # Entirely transparent: one endpoint is enough, c0 <= c1 selects
        # punch-through and every index is 3.
        return bytes([0, 0, 0, 0, 0xFF, 0xFF, 0xFF, 0xFF])

    low = tuple(min(texel[c] for texel in opaque) for c in range(3))
    high = tuple(max(texel[c] for texel in opaque) for c in range(3))
    c0, c1 = pack565(high), pack565(low)
    if punch:
        if c0 > c1:
            c0, c1 = c1, c0
        entries = palette(c0, c1, True)
        indices = []
        for texel in texels:
            index, _ = _nearest(texel, entries, 3) if texel[3] >= 128 else (3, 0)
            indices.append(3 if texel[3] < 128 else index)
    else:
        if c0 <= c1:
            # Force four-colour mode.  A solid block quantizes to c0 == c1;
            # dropping c1 by one keeps c0 > c1 and stays within 1 LSB.
            if c0 == 0:
                c1 = 0
                c0 = 1
            else:
                c1 = c0 - 1
        entries = palette(c0, c1, False)
        indices = [_nearest(texel, entries, 4)[0] for texel in texels]

    bits = 0
    for i, index in enumerate(indices):
        bits |= index << (2 * i)
    return bytes([
        c0 & 0xFF, c0 >> 8, c1 & 0xFF, c1 >> 8,
        bits & 0xFF, (bits >> 8) & 0xFF, (bits >> 16) & 0xFF, (bits >> 24) & 0xFF,
    ])


def decode_block(block: bytes) -> list[tuple[int, int, int, int]]:
    if len(block) != 8:
        raise ValueError("a BC1 block is 8 bytes")
    c0 = block[0] | block[1] << 8
    c1 = block[2] | block[3] << 8
    bits = block[4] | block[5] << 8 | block[6] << 16 | block[7] << 24
    entries = palette(c0, c1, c0 <= c1)
    return [entries[(bits >> (2 * i)) & 3] for i in range(16)]


def decode_block_four_color(block: bytes) -> list[tuple[int, int, int, int]]:
    """Decode a BC2/BC3 colour half, which is always four-colour."""
    if len(block) != 8:
        raise ValueError("a BC1 colour block is 8 bytes")
    c0 = block[0] | block[1] << 8
    c1 = block[2] | block[3] << 8
    bits = block[4] | block[5] << 8 | block[6] << 16 | block[7] << 24
    entries = palette(c0, c1, False)
    return [entries[(bits >> (2 * i)) & 3] for i in range(16)]


def encode_image(rgba: bytes | bytearray, width: int, height: int) -> bytes:
    if len(rgba) != width * height * 4:
        raise ValueError("RGBA buffer does not match the dimensions")
    output = bytearray()
    for by in range(0, height, 4):
        for bx in range(0, width, 4):
            block = []
            for y in range(4):
                for x in range(4):
                    px = min(bx + x, width - 1)
                    py = min(by + y, height - 1)
                    offset = (py * width + px) * 4
                    block.append(tuple(rgba[offset:offset + 4]))
            output += encode_block(block)
    return bytes(output)


def decode_image(data: bytes, width: int, height: int) -> bytearray:
    blocks_x = (width + 3) // 4
    blocks_y = (height + 3) // 4
    if len(data) != blocks_x * blocks_y * 8:
        raise ValueError("BC1 buffer does not match the dimensions")
    output = bytearray(width * height * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            offset = (by * blocks_x + bx) * 8
            texels = decode_block(data[offset:offset + 8])
            for y in range(4):
                py = by * 4 + y
                if py >= height:
                    break
                for x in range(4):
                    px = bx * 4 + x
                    if px >= width:
                        break
                    dst = (py * width + px) * 4
                    output[dst:dst + 4] = bytes(texels[y * 4 + x])
    return output


# --- BC2/BC3 reference and the BC1 demotion candidate -----------------------
#
# BC2 and BC3 share BC1's 8-byte colour block; the second 8 bytes hold alpha.
# The encoder below is intentionally simple and exists only to synthesise a
# reference for the quality comparison.  It is not a production encoder.
#
# The candidate studied here is deliberately different from T009-I/J: instead
# of re-encoding BC2/BC3 into a new 8-bpp container (ASTC 4x4) or a 16-bpp
# packed format, it keeps the game's BC1 colour bytes and *drops the alpha
# half* when the decoded alpha is provably trivial (all 255, or only 0/255,
# which BC1 punch-through stores exactly).  Cost: 4 bpp instead of 8 bpp.

BC1_BPP = 4
BC23_BPP = 8
ABGR4_BPP = 16


def encode_block_rgb(texels: list[tuple[int, int, int, int]]) -> bytes:
    """BC1 four-colour block, ignoring alpha (BC2/BC3 colour half)."""
    return encode_block([(texel[0], texel[1], texel[2], 255) for texel in texels])


def encode_bc2_block(texels: list[tuple[int, int, int, int]]) -> bytes:
    rgb = encode_block_rgb(texels)
    nibbles = [max(0, min(15, (texel[3] * 15 + 127) // 255)) for texel in texels]
    packed = bytearray(8)
    for i, value in enumerate(nibbles):
        packed[i // 2] |= value << (4 * (i % 2))
    # BC2/BC3 store alpha first and the BC1 colour half second; see
    # SPBCDecodeBlock in spbcdecode.c (colour at block + 8).
    return bytes(packed) + rgb


def decode_bc2_alpha(block: bytes) -> list[int]:
    if len(block) != 16:
        raise ValueError("a BC2 block is 16 bytes")
    values = []
    for i in range(16):
        nibble = (block[i // 2] >> (4 * (i % 2))) & 15
        values.append(nibble * 17)  # UNORM4 expansion, as the hardware does
    return values


def _bc3_alpha_palette(a0: int, a1: int) -> list[int]:
    if a0 > a1:
        return [a0, a1] + [((8 - i) * a0 + (i - 1) * a1) // 7 for i in range(2, 8)]
    return [a0, a1] + [((6 - i) * a0 + (i - 1) * a1) // 5 for i in range(2, 6)] + [0, 255]


def encode_bc3_block(texels: list[tuple[int, int, int, int]]) -> bytes:
    rgb = encode_block_rgb(texels)
    alpha = [texel[3] for texel in texels]
    low, high = min(alpha), max(alpha)
    if low == high:
        a0, a1, count = low, high, 6
    else:
        a0, a1, count = high, low, 8
    entries = _bc3_alpha_palette(a0, a1)
    indices = []
    for value in alpha:
        best = min(range(count), key=lambda i: (abs(entries[i] - value), i))
        indices.append(best)
    bits = 0
    for i, index in enumerate(indices):
        bits |= index << (3 * i)
    packed = bytearray(6)
    for i in range(6):
        packed[i] = (bits >> (8 * i)) & 0xFF
    return bytes([a0, a1]) + bytes(packed) + rgb


def decode_bc3_alpha(block: bytes) -> list[int]:
    if len(block) != 16:
        raise ValueError("a BC3 block is 16 bytes")
    a0, a1 = block[0], block[1]
    entries = _bc3_alpha_palette(a0, a1)
    bits = int.from_bytes(block[2:8], "little")
    return [entries[(bits >> (3 * i)) & 7] for i in range(16)]


def _encode_blocks(rgba: bytes | bytearray, width: int, height: int,
                   block_codec) -> bytes:
    output = bytearray()
    for by in range(0, height, 4):
        for bx in range(0, width, 4):
            block = []
            for y in range(4):
                for x in range(4):
                    px = min(bx + x, width - 1)
                    py = min(by + y, height - 1)
                    offset = (py * width + px) * 4
                    block.append(tuple(rgba[offset:offset + 4]))
            output += block_codec(block)
    return bytes(output)


def encode_bc2_image(rgba: bytes | bytearray, width: int, height: int) -> bytes:
    return _encode_blocks(rgba, width, height, encode_bc2_block)


def encode_bc3_image(rgba: bytes | bytearray, width: int, height: int) -> bytes:
    return _encode_blocks(rgba, width, height, encode_bc3_block)


def _decode_bc23_image(data: bytes, width: int, height: int, alpha_codec) -> bytearray:
    blocks_x = (width + 3) // 4
    blocks_y = (height + 3) // 4
    if len(data) != blocks_x * blocks_y * 16:
        raise ValueError("BC2/BC3 buffer does not match the dimensions")
    output = bytearray(width * height * 4)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            offset = (by * blocks_x + bx) * 16
            block = data[offset:offset + 16]
            texels = decode_block_four_color(block[8:16])
            alpha = alpha_codec(block)
            for y in range(4):
                py = by * 4 + y
                if py >= height:
                    break
                for x in range(4):
                    px = bx * 4 + x
                    if px >= width:
                        break
                    dst = (py * width + px) * 4
                    texel = texels[y * 4 + x]
                    output[dst:dst + 4] = bytes((texel[0], texel[1], texel[2], alpha[y * 4 + x]))
    return output


def decode_bc2_image(data: bytes, width: int, height: int) -> bytearray:
    return _decode_bc23_image(data, width, height, decode_bc2_alpha)


def decode_bc3_image(data: bytes, width: int, height: int) -> bytearray:
    return _decode_bc23_image(data, width, height, decode_bc3_alpha)


def abgr4_image(rgba: bytes | bytearray) -> bytes:
    """Pack RGBA8 to 4 bits per channel (16 bpp), the T009-J 16-bpp baseline."""
    output = bytearray(len(rgba) // 2)
    for i in range(0, len(rgba), 4):
        r, g, b, a = rgba[i:i + 4]
        word = (_quantize(r, 4) | _quantize(g, 4) << 4 |
                _quantize(b, 4) << 8 | _quantize(a, 4) << 12)
        output[i // 2] = word & 0xFF
        output[i // 2 + 1] = word >> 8
    return bytes(output)


def decode_abgr4(data: bytes) -> bytearray:
    output = bytearray(len(data) * 2)
    for i in range(0, len(data), 2):
        word = data[i] | data[i + 1] << 8
        for c in range(4):
            output[i * 2 + c] = _expand(word >> (4 * c) & 15, 4)
    return output


def alpha_class(rgba: bytes | bytearray) -> str:
    """Classify the decoded alpha of a whole texture (all mips/slices in a real use)."""
    values = set(rgba[3::4])
    if values == {255}:
        return "opaque"
    if values <= {0, 255}:
        return "binary"
    return "graded"



def _grain(x: int, y: int, seed: int) -> int:
    value = (x * 374761393 + y * 668265263 + seed * 2147483647) & 0xFFFFFFFF
    value = (value ^ (value >> 13)) * 1274126177 & 0xFFFFFFFF
    return (value ^ (value >> 16)) & 0xFF


def fixtures(size: int = SIZE) -> dict[str, bytearray]:
    """Four deterministic RGBA images used by every BC comparison."""
    images: dict[str, bytearray] = {}
    for name in ("gradient", "grid", "foliage", "text"):
        images[name] = bytearray(size * size * 4)

    for y in range(size):
        for x in range(size):
            i = (y * size + x) * 4
            g = images["gradient"]
            g[i] = x * 255 // (size - 1)
            g[i + 1] = y * 255 // (size - 1)
            g[i + 2] = (x + y) * 255 // (2 * (size - 1))
            g[i + 3] = 255

            grid = images["grid"]
            line = (x % 8 == 0) or (y % 8 == 0)
            grid[i] = 230 if line else 24
            grid[i + 1] = 214 if line else 28
            grid[i + 2] = 160 if line else 34
            grid[i + 3] = 255

            # Elliptical leaf mask with a noisy green/brown interior.  The
            # mask is binary, so BC1 punch-through should preserve alpha.
            foliage = images["foliage"]
            u, v = x % 32 - 16, y % 32 - 16
            inside = u * u + 3 * v * v < 205 + (x // 32) * 7
            noise = _grain(x, y, 7) % 49 - 24
            foliage[i] = max(0, min(255, 46 + noise))
            foliage[i + 1] = max(0, min(255, 114 + x // 16 + noise))
            foliage[i + 2] = max(0, min(255, 51 + noise))
            foliage[i + 3] = 255 if inside else 0

            # Glyph-like stem and bowl with antialiased coverage.  BC1 can
            # only keep alpha 0/255, so the soft edge is expected to fail.
            text = images["text"]
            su, sv = x % 32, y % 32
            stem = abs(su - 7)
            dx, dy = su - 16, sv - 16
            bowl = abs(dx * dx + dy * dy - 100)
            ink = su < 16
            text[i] = 235 if ink else 110
            text[i + 1] = 225
            text[i + 2] = 155 if ink else 245
            if (stem <= 1 and 5 <= sv < 27) or bowl < 24:
                text[i + 3] = 255
            elif (stem == 2 and 4 <= sv < 28) or bowl < 48:
                text[i + 3] = 170
            elif (stem == 3 and 4 <= sv < 28) or bowl < 72:
                text[i + 3] = 85
            else:
                text[i + 3] = 0
    return images


def _ssim_channel(reference: bytes | bytearray, decoded: bytes | bytearray,
                  width: int, height: int, channel: int, visible_only: bool) -> float:
    """Mean 8x8-window SSIM for one RGBA channel.

    With visible_only, a window counts only when every reference texel has
    alpha >= 128; RGB in punch-through transparent texels is not meaningful.
    """
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    total = 0.0
    windows = 0
    for by in range(0, height - 7, 8):
        for bx in range(0, width - 7, 8):
            values_ref = []
            values_dec = []
            for y in range(by, by + 8):
                for x in range(bx, bx + 8):
                    i = (y * width + x) * 4
                    if visible_only and reference[i + 3] < 128:
                        continue
                    values_ref.append(reference[i + channel])
                    values_dec.append(decoded[i + channel])
            if len(values_ref) < 8:
                continue
            mean_ref = sum(values_ref) / len(values_ref)
            mean_dec = sum(values_dec) / len(values_dec)
            var_ref = sum((v - mean_ref) ** 2 for v in values_ref) / len(values_ref)
            var_dec = sum((v - mean_dec) ** 2 for v in values_dec) / len(values_dec)
            covariance = sum((a - mean_ref) * (b - mean_dec)
                             for a, b in zip(values_ref, values_dec)) / len(values_ref)
            numerator = (2 * mean_ref * mean_dec + c1) * (2 * covariance + c2)
            denominator = (mean_ref ** 2 + mean_dec ** 2 + c1) * (var_ref + var_dec + c2)
            total += numerator / denominator
            windows += 1
    return total / windows if windows else math.nan


def metrics(reference: bytes | bytearray, decoded: bytes | bytearray,
            width: int, height: int) -> dict[str, float | int]:
    """RGB PSNR/SSIM over visible texels, alpha PSNR/SSIM over all, max errors."""
    rgb_error = 0
    rgb_samples = 0
    rgb_max = 0
    alpha_error = 0
    alpha_samples = 0
    alpha_max = 0
    mask_max = 0
    for i in range(0, width * height * 4, 4):
        ref_alpha = reference[i + 3]
        if ref_alpha >= 128:
            for c in range(3):
                delta = abs(reference[i + c] - decoded[i + c])
                rgb_error += delta * delta
                rgb_max = max(rgb_max, delta)
            rgb_samples += 3
        delta = abs(ref_alpha - decoded[i + 3])
        alpha_error += delta * delta
        alpha_max = max(alpha_max, delta)
        if ref_alpha in (0, 255):
            mask_max = max(mask_max, delta)
        alpha_samples += 1
    rgb_ssim = [_ssim_channel(reference, decoded, width, height, c, True) for c in range(3)]
    return {
        "rgb_psnr": _psnr(rgb_error, rgb_samples),
        "rgb_max": rgb_max,
        "rgb_ssim": sum(rgb_ssim) / 3,
        "alpha_psnr": _psnr(alpha_error, alpha_samples),
        "alpha_max": alpha_max,
        "alpha_ssim": _ssim_channel(reference, decoded, width, height, 3, False),
        "mask_max": mask_max,
    }


def _psnr(error: int, samples: int) -> float:
    if samples == 0 or error == 0:
        return math.inf
    mse = error / samples
    return 10 * math.log10(255.0 * 255.0 / mse)


def evaluate(size: int = SIZE) -> list[dict[str, object]]:
    rows = []
    for name, rgba in fixtures(size).items():
        start = time.perf_counter()
        encoded = encode_image(rgba, size, size)
        elapsed = time.perf_counter() - start
        decoded = decode_image(encoded, size, size)
        row = {
            "fixture": name,
            "blocks": (size // 4) ** 2,
            "bpp": 64.0 / 16,
            "bytes": len(encoded),
            "mps": size * size / elapsed / 1e6,
            **metrics(rgba, decoded, size, size),
        }
        rows.append(row)
    return rows


def fix_bc1_color_block(block: bytes) -> bytes:
    """Make a BC2/BC3 four-colour half decode identically as a BC1 block.

    BC2/BC3 always decode their colour half in four-colour mode, even when
    c0 <= c1.  BC1 treats c0 <= c1 as three-colour/punch-through, so a raw
    byte copy would change the palette and make index 3 transparent.  For
    c0 < c1, swap the endpoints and remap 0<->1 and 2<->3 (XOR one in every
    two-bit field).  For c0 == c1, every index maps to colour 0 so index 3 is
    never selected.  c0 > c1 is already four-colour and is copied as is.
    """
    if len(block) != 8:
        raise ValueError("a BC1 colour block is 8 bytes")
    c0 = block[0] | block[1] << 8
    c1 = block[2] | block[3] << 8
    if c0 < c1:
        indices = int.from_bytes(block[4:8], "little") ^ 0x55555555
        return bytes([block[2], block[3], block[0], block[1]]) + indices.to_bytes(4, "little")
    if c0 == c1:
        return block[:4] + b"\x00\x00\x00\x00"
    return block


def demote_blocks(blocks: bytes, kind: int, rgba: bytes | bytearray,
                  width: int, height: int) -> bytes:
    """BC2/BC3 -> BC1 (4 bpp).

    Opaque textures reuse the BC1 colour half at bytes 8..15 and apply the
    per-block fix above.  Binary alpha needs BC1 punch-through, so those
    blocks are re-encoded; graded alpha is not eligible at all (the caller
    still gets the forced result for the rejection table).
    """
    if kind not in (2, 3):
        raise ValueError("only BC2 and BC3 have an alpha half")
    if alpha_class(rgba) == "opaque":
        return b"".join(fix_bc1_color_block(blocks[i + 8:i + 16])
                        for i in range(0, len(blocks), 16))
    return encode_image(rgba, width, height)


def evaluate_bc23(size: int = SIZE) -> list[dict[str, object]]:
    """Compare BC2/BC3 references with the BC1-demotion candidate and ABGR4.

    Historical gate (T009-J-REPORT.md:47): RGB >= 40 dB and alpha max error
    <= 4 (BC2) / <= 8 (BC3) against the BC-decoded reference.  That absolute
    RGB gate fails the BC1 baseline itself on some content here (gradient is
    38.68 dB), so the operative gate for a demotion that reuses BC1 colour is
    no-regression against the BC2/BC3 reference in the original-image domain
    (RGB >= ref - 0.5 dB, SSIM >= ref - 0.005) plus the same alpha limit.
    The 0.5 dB / 0.005 tolerance is a proposal of this study.  Opaque
    demotion applies the per-block c0/c1 fix in fix_bc1_color_block.
    """
    images = fixtures(size)
    rows: list[dict[str, object]] = []
    for kind, encode, decode in (
        (2, encode_bc2_image, decode_bc2_image),
        (3, encode_bc3_image, decode_bc3_image),
    ):
        alpha_limit = 4 if kind == 2 else 8
        for name, rgba in images.items():
            blocks = encode(rgba, size, size)
            reference = decode(blocks, size, size)
            classified = alpha_class(reference)
            ref_bytes = len(blocks)
            ref_to_original = metrics(rgba, reference, size, size)

            demoted_blocks = demote_blocks(blocks, kind, reference, size, size)
            demoted = decode_image(demoted_blocks, size, size)
            demoted_metrics = metrics(reference, demoted, size, size)
            demoted_to_original = metrics(rgba, demoted, size, size)
            alpha_ok = demoted_metrics["alpha_max"] <= alpha_limit
            no_regression = (
                demoted_to_original["rgb_psnr"] >= ref_to_original["rgb_psnr"] - 0.5 and
                demoted_to_original["rgb_ssim"] >= ref_to_original["rgb_ssim"] - 0.005
            )
            if classified == "graded":
                status, reason = "rejected", "graded alpha"
            elif not alpha_ok:
                status, reason = "rejected", "alpha above gate"
            elif classified == "opaque":
                status, reason = "approved (fix)", "exact RGB/alpha"
            elif no_regression:
                status, reason = "approved", "binary alpha"
            else:
                status, reason = "rejected", "RGB regression"
            rows.append({
                "kind": kind,
                "fixture": name,
                "format": "BC1 demote",
                "bpp": BC1_BPP,
                "bytes": len(demoted_blocks),
                "saved": ref_bytes - len(demoted_blocks),
                "alpha_class": classified,
                "status": status,
                "reason": reason,
                "rgb_ref": demoted_metrics["rgb_psnr"],
                "ssim_ref": demoted_metrics["rgb_ssim"],
                "alpha_ref": demoted_metrics["alpha_psnr"],
                "alpha_max": demoted_metrics["alpha_max"],
                "rgb_original": demoted_to_original["rgb_psnr"],
                "ssim_original": demoted_to_original["rgb_ssim"],
                "ref_rgb_original": ref_to_original["rgb_psnr"],
                "ref_ssim_original": ref_to_original["rgb_ssim"],
            })

            packed = abgr4_image(reference)
            unpacked = decode_abgr4(packed)
            abgr_metrics = metrics(reference, unpacked, size, size)
            abgr_gate = (abgr_metrics["rgb_psnr"] >= 40 and
                         abgr_metrics["alpha_max"] <= alpha_limit)
            rows.append({
                "kind": kind,
                "fixture": name,
                "format": "ABGR4",
                "bpp": ABGR4_BPP,
                "bytes": len(packed),
                "saved": ref_bytes - len(packed),
                "alpha_class": classified,
                "status": "approved" if abgr_gate else "rejected",
                "reason": "" if abgr_gate else "RGB below gate",
                "rgb_ref": abgr_metrics["rgb_psnr"],
                "ssim_ref": abgr_metrics["rgb_ssim"],
                "alpha_ref": abgr_metrics["alpha_psnr"],
                "alpha_max": abgr_metrics["alpha_max"],
                "rgb_original": None,
                "ssim_original": None,
                "ref_rgb_original": ref_to_original["rgb_psnr"],
                "ref_ssim_original": ref_to_original["rgb_ssim"],
            })

            rows.append({
                "kind": kind,
                "fixture": name,
                "format": f"BC{kind} ref",
                "bpp": BC23_BPP,
                "bytes": ref_bytes,
                "saved": 0,
                "alpha_class": classified,
                "status": "reference",
                "reason": "",
                "rgb_ref": ref_to_original["rgb_psnr"],
                "ssim_ref": ref_to_original["rgb_ssim"],
                "alpha_ref": ref_to_original["alpha_psnr"],
                "alpha_max": ref_to_original["alpha_max"],
                "rgb_original": ref_to_original["rgb_psnr"],
                "ssim_original": ref_to_original["rgb_ssim"],
                "ref_rgb_original": ref_to_original["rgb_psnr"],
                "ref_ssim_original": ref_to_original["rgb_ssim"],
            })
    return rows


def format_bc23_table(rows: list[dict[str, object]]) -> str:
    header = (
        f"{'kind':<5} {'fixture':<10} {'format':<12} {'bpp':>4} {'bytes':>6} "
        f"{'RGBref':>8} {'SSIMref':>8} {'alfaMax':>8} {'RGBorig':>8} {'SSIMorig':>8} "
        f"{'status':>14} {'reason':<18}"
    )
    lines = [header, "-" * len(header)]
    for row in rows:
        original = row["rgb_original"]
        original_ssim = row["ssim_original"]
        original_text = f"{original:>8.2f}" if isinstance(original, float) else f"{'-':>8}"
        ssim_text = f"{original_ssim:>8.3f}" if isinstance(original_ssim, float) else f"{'-':>8}"
        lines.append(
            f"BC{row['kind']:<3} {row['fixture']:<10} {row['format']:<12} "
            f"{row['bpp']:>4} {row['bytes']:>6} {row['rgb_ref']:>8.2f} "
            f"{row['ssim_ref']:>8.3f} {row['alpha_max']:>8} {original_text} {ssim_text} "
            f"{row['status']:>14} {row['reason']:<18}"
        )
    return "\n".join(lines)


def format_table(rows: list[dict[str, object]]) -> str:
    header = (
        f"{'fixture':<10} {'blocks':>6} {'bpp':>4} {'RGB dB':>8} {'RGB max':>7} "
        f"{'RGB SSIM':>9} {'alfa dB':>8} {'alfa max':>8} {'alfa SSIM':>9} "
        f"{'mask max':>8} {'MPix/s':>7}"
    )
    lines = [header, "-" * len(header)]
    for row in rows:
        lines.append(
            f"{row['fixture']:<10} {row['blocks']:>6} {row['bpp']:>4.0f} "
            f"{row['rgb_psnr']:>8.2f} {row['rgb_max']:>7} {row['rgb_ssim']:>9.3f} "
            f"{row['alpha_psnr']:>8.2f} {row['alpha_max']:>8} {row['alpha_ssim']:>9.3f} "
            f"{row['mask_max']:>8} {row['mps']:>7.2f}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--size", type=int, default=SIZE, help="image side (multiple of 4)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--bc23", action="store_true",
                        help="evaluate BC2/BC3 references and candidates instead of the BC1 baseline")
    args = parser.parse_args()
    if args.size <= 0 or args.size % 4:
        parser.error("--size must be a positive multiple of 4")
    if args.bc23:
        rows = evaluate_bc23(args.size)
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print(f"BC2/BC3 quality, {args.size}x{args.size} synthetic RGBA, 4x4 blocks")
            print("Gates: T009-J-REPORT.md:47 (RGB >= 40 dB; alpha max <= 4 BC2 / <= 8 BC3)")
            print(format_bc23_table(rows))
        return
    rows = evaluate(args.size)
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"BC1 baseline, {args.size}x{args.size} synthetic RGBA, min/max endpoints, punch-through")
        print(format_table(rows))


if __name__ == "__main__":
    main()
