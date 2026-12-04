#!/usr/bin/env python3
"""Small, deterministic CPU reference; timings are not GPU measurements."""
import argparse
import importlib.util
import json
import math
from pathlib import Path
import random
import time

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('bcq', ROOT / 'research/bc-quality/bcq.py')
bcq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bcq)


def fixtures(n=32):
    rng = random.Random(1601)
    images = {name: [] for name in ('gradient', 'grid', 'diagonal', 'text', 'foliage', 'hud')}
    for y in range(n):
        for x in range(n):
            images['gradient'].append(round(255 * (x + y) / (2 * (n - 1))))
            images['grid'].append(255 if x % 8 == 0 or y % 8 == 0 else 0)
            images['diagonal'].append(255 if x >= y else 0)
            images['text'].append(255 if (x % 8 == 2 and 4 <= y % 12 <= 9) or (y % 12 in (4, 7) and 2 <= x % 8 <= 5) else 0)
            images['foliage'].append(rng.randrange(256))
            images['hud'].append(255 if (4 <= x < n - 4 and y in (4, 12, n - 5)) or (4 <= y < n - 4 and x in (4, n - 5)) else 0)
    return images


def kernel(name, x):
    x = abs(x)
    if name == 'bilinear':
        return max(0, 1 - x)
    if name == 'bicubic':
        return 1.5*x**3 - 2.5*x*x + 1 if x < 1 else (-0.5*x**3 + 2.5*x*x - 4*x + 2 if x < 2 else 0)
    if x == 0:
        return 1
    return math.sin(math.pi*x) * math.sin(math.pi*x/3) / (math.pi**2*x*x/3) if x < 3 else 0


def resize(src, width, height, outw, outh, method):
    result = []
    radius = {'bilinear': 1, 'bicubic': 2, 'lanczos3': 3}.get(method, 0)
    for y in range(outh):
        sy = (y + .5) * height / outh - .5
        for x in range(outw):
            sx = (x + .5) * width / outw - .5
            if method == 'nearest':
                result.append(src[min(height-1, max(0, round(sy))) * width + min(width-1, max(0, round(sx)))])
                continue
            value = weight = 0.0
            for yy in range(math.floor(sy)-radius+1, math.floor(sy)+radius+1):
                wy = kernel(method, sy-yy)
                for xx in range(math.floor(sx)-radius+1, math.floor(sx)+radius+1):
                    w = wy * kernel(method, sx-xx)
                    value += src[min(height-1, max(0, yy))*width + min(width-1, max(0, xx))] * w
                    weight += w
            result.append(max(0, min(255, round(value / weight))))
    return result


def sharpen(image, n, amount):
    out = []
    for y in range(n):
        for x in range(n):
            neighbors = [image[min(n-1, max(0, y+dy))*n + min(n-1, max(0, x+dx))] for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
            v = image[y*n+x]
            out.append(max(0, min(255, round(v + amount * (v - sum(neighbors)/9)))))
    return out


def measure(original, result, n):
    rgba = lambda values: bytes(c for v in values for c in (v, v, v, 255))
    m = bcq.metrics(rgba(original), rgba(result), n, n)
    gradients = [abs(result[y*n+x] - result[y*n+x-1]) for y in range(n) for x in range(1, n)]
    # Error on constant reference pixels adjacent to a strong reference edge.
    halo = []
    for y in range(1, n-1):
        for x in range(1, n-1):
            i = y*n+x
            if all(original[j] == original[i] for j in (i-1, i+1, i-n, i+n)) and any(abs(original[j]-original[i]) >= 128 for j in (i-2, i+2) if 0 <= j < n*n):
                halo.append(abs(result[i]-original[i]))
    return {'psnr': m['rgb_psnr'], 'ssim': m['rgb_ssim'], 'gradient': sum(gradients)/len(gradients), 'halo_error': sum(halo)/len(halo) if halo else None}


def run(n=32, amount=0.5):
    rows = []
    for name, original in fixtures(n).items():
        for scale in (.5, .75):
            low = resize(original, n, n, round(n*scale), round(n*scale), 'bilinear')
            for method in ('nearest', 'bilinear', 'bicubic', 'lanczos3'):
                for sharp in (False, True):
                    start = time.perf_counter()
                    image = resize(low, round(n*scale), round(n*scale), n, n, method)
                    if sharp:
                        image = sharpen(image, n, amount)
                    seconds = time.perf_counter()-start
                    rows.append(dict(image=name, scale=scale, method=method, sharpen=sharp, seconds=seconds, **measure(original, image, n)))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--amount', type=float, default=.5)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    rows = run(amount=args.amount)
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print('image scale method sharp PSNR SSIM gradient halo seconds')
        for r in rows:
            print('{image} {scale:.2f} {method} {sharpen} {psnr:.2f} {ssim:.4f} {gradient:.2f} {halo_error} {seconds:.4f}'.format(**r))


if __name__ == '__main__':
    main()
