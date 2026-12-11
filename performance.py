"""Bounded process-local timings. Only numeric summaries cross to Settings."""
from collections import deque
from math import ceil, isfinite
from statistics import median
from threading import Lock


STAGES = ("record_start", "stop_to_text", "transcribe", "format", "insert",
          "stop_to_finish", "model_load")
SUFFIXES = ("median_ms", "p95_ms", "count")
FIELDS = frozenset(f"perf_{stage}_{suffix}" for stage in STAGES for suffix in SUFFIXES)


class Timings:
    def __init__(self):
        self._samples = {stage: deque(maxlen=64) for stage in STAGES}
        self._lock = Lock()

    def add(self, stage, seconds):
        if isfinite(seconds) and seconds >= 0:
            with self._lock:
                self._samples[stage].append(seconds * 1000)

    def summary(self):
        with self._lock:
            fields = {}
            for stage, samples in self._samples.items():
                if samples:
                    count = len(samples)
                    values = (round(median(samples)), round(sorted(samples)[ceil(count * .95) - 1]), count)
                    fields.update((f"perf_{stage}_{suffix}", value)
                                  for suffix, value in zip(SUFFIXES, values))
            return fields
