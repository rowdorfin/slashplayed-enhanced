#!/usr/bin/env python3
"""Offline world-scale controller and open-loop synthetic replay."""
import argparse
from collections import deque
import json
import math


class Controller:
    def __init__(self, minimum=0.5, maximum=1.0, step=0.05, window=30,
                 cooldown=60, recovery=180):
        levels = (maximum - minimum) / step
        if minimum <= 0 or maximum < minimum or step <= 0 or abs(levels - round(levels)) > 1e-8 or min(window, cooldown, recovery) < 1:
            raise ValueError('invalid controller parameters')
        self.minimum, self.step, self.top = minimum, step, round(levels)
        self.level = self.top
        self.window, self.cooldown, self.recovery = window, cooldown, recovery
        self.samples = deque(maxlen=window)
        self.since_change = cooldown
        self.good = 0

    @property
    def world_scale(self):
        return round(self.minimum + self.level * self.step, 6)

    def update(self, frame_ms):
        if not math.isfinite(frame_ms) or frame_ms <= 0:
            raise ValueError('frame time must be finite and positive')
        self.samples.append(frame_ms)
        self.since_change += 1
        average = sum(self.samples) / len(self.samples)
        self.good = self.good + 1 if average < 29.0 else 0
        # A single severe spike warrants one quick step; cooldown prevents a cascade.
        if self.since_change >= self.cooldown and self.level > 0 and (frame_ms >= 100 or (len(self.samples) == self.window and average > 36.0)):
            self.level -= 1
            self.since_change = 0
            self.good = 0
        elif self.since_change >= self.cooldown and self.level < self.top and self.good >= self.recovery:
            self.level += 1
            self.since_change = 0
            self.good = 0
        return self.world_scale


def replay(frames):
    controller = Controller()
    previous = controller.world_scale
    changes = 0
    total_scale = outside_ms = total_ms = 0.0
    count = 0
    for frame in frames:
        scale = controller.update(frame)
        changes += scale != previous
        previous = scale
        total_scale += scale
        total_ms += frame
        outside_ms += frame if frame > 1000 / 30 else 0
        count += 1
    return {'frames': count, 'scale_changes': changes, 'mean_scale': total_scale / count if count else None,
            'time_over_target_ms': outside_ms, 'total_time_ms': total_ms, 'final_scale': previous}


def from_logan(data):
    """Synthesize quantile-shaped frames, not the actual ordering or timings."""
    series = data['stats']['series']
    frames = []
    for row in series:
        n = max(100, round(row['fps'] * 30))
        # Sorted synthetic percentiles; interleave to avoid invented long runs.
        for i in range(n):
            percentile = (i * 73 % 100)
            frames.append(row['p99_ms'] if percentile >= 99 else row['p95_ms'] if percentile >= 94 else row['p50_ms'])
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logan_json', help='JSON produced by logan.py --json')
    args = parser.parse_args()
    with open(args.logan_json, encoding='utf-8') as f:
        data = json.load(f)
    print(json.dumps(replay(from_logan(data)), indent=2))


if __name__ == '__main__':
    main()
