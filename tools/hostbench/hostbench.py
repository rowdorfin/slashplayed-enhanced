#!/usr/bin/env python3
"""Host-only synthetic benchmark; no GPU upload is performed."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('bcq', ROOT / 'research/bc-quality/bcq.py')
bcq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bcq)

def fixtures(side=32, seed=1601):
    rng = random.Random(seed)
    return bytes(rng.randrange(256) for _ in range(side * side * 4))

def run(side=32, repeats=3, compiler='cc'):
    if side < 4 or side % 4 or repeats < 1:
        raise ValueError('side must be a positive multiple of 4; repeats must be positive')
    rgba = fixtures(side)
    results = {}
    for name, encode, decode in [('bc1', bcq.encode_image, bcq.decode_image),
            ('bc2', bcq.encode_bc2_image, bcq.decode_bc2_image),
            ('bc3', bcq.encode_bc3_image, bcq.decode_bc3_image)]:
        data = encode(rgba, side, side)
        start = time.perf_counter()
        for _ in range(repeats):
            decoded = decode(data, side, side)
        elapsed = time.perf_counter() - start
        results[name] = {'input_bytes': len(data), 'output_bytes': len(decoded),
                         'iterations': repeats, 'seconds': elapsed,
                         'input_bytes_per_second': len(data) * repeats / elapsed,
                         'decoded_sha256': hashlib.sha256(decoded).hexdigest()}
    source = bytearray(rgba)
    target = bytearray(len(source))
    start = time.perf_counter()
    for _ in range(repeats):
        target[:] = source
    elapsed = time.perf_counter() - start
    results['simulated_copy'] = {'bytes_per_copy': len(source), 'iterations': repeats,
                                 'seconds': elapsed, 'bytes_per_second': len(source) * repeats / elapsed}
    # Run the existing research harness unmodified, with its production transcode.
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'chain'
        metal = ROOT / 'shims/metal'
        try:
            subprocess.run([compiler, '-O2', '-std=c11', '-I' + str(metal),
                            str(ROOT / 'research/bc-quality/chain.c'),
                            *(str(metal / f) for f in ('spbcdecode.c', 'spbcastc.c', 'spbclayout.c')),
                            '-lm', '-o', str(exe)], check=True, capture_output=True)
            output = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
            match = re.search(r'transcode 1024x1024 x(\d+): ([\d.]+) MPix/s', output)
            if not match or 'partial rect 2x1 blocks at (1,1): PASS' not in output:
                raise RuntimeError('research harness output incomplete')
            count = 1024 * 1024 * int(match.group(1))
            results['astc'] = {'status': 'ran', 'pixels': count, 'input_bytes': count // 2,
                               'output_bytes': count, 'pixels_per_second': float(match.group(2)) * 1e6,
                               'source': 'research/bc-quality/chain.c'}
        except (OSError, subprocess.CalledProcessError) as exc:
            results['astc'] = {'status': 'unavailable', 'reason': str(exc)}
    return {'seed': 1601, 'side': side, 'fixture_sha256': hashlib.sha256(rgba).hexdigest(), 'results': results}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--side', type=int, default=32)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--compiler', default='cc')
    args = parser.parse_args()
    print(json.dumps(run(args.side, args.repeats, args.compiler), indent=2))

if __name__ == '__main__':
    main()
