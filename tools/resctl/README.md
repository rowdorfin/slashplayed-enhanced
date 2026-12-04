# Offline world-scale controller

`python3 -m unittest discover -s tools/resctl -v`

`python3 scripts/logan/logan.py --json ../work-t009k/logs/2342af8-spconsole.log > /tmp/resctl-log.json`

`python3 tools/resctl/resctl.py /tmp/resctl-log.json`

The controller emits world scale only; it does not control UI or any game.
It uses a 30-frame moving average, down threshold 36 ms, up threshold 29 ms,
60-frame cooldown, and 180 consecutive good frames for recovery. A frame of
100 ms or more can trigger a single immediate downward step after cooldown.
These thresholds are prototype choices, not calibrated device measurements.

The log replay constructs synthetic frames from each 30-second window's FPS,
p50, p95, and p99; it does not reconstruct the original order, distribution,
or exact elapsed time. It applies the recorded workload regardless of scale:
there is no model of how changing scale affects frame times. The fraction of
time above target counts the full duration of frames exceeding 1000/30 ms;
mean scale is frame-weighted. Results cannot establish actual FPS improvement.
