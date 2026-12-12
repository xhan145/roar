"""Offline Windows benchmark using a fixed, locally synthesized utterance."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import tempfile
import time

from benchmark_transcription import load_audio, synth_wav


def summary(samples):
    return [round(statistics.median(samples), 3),
            round(sorted(samples)[math.ceil(len(samples) * .95) - 1], 3)]


def working_set_mib():
    class Counters(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("faults", wintypes.DWORD),
            ("peak", ctypes.c_size_t), ("working", ctypes.c_size_t),
            ("peak_paged", ctypes.c_size_t), ("paged", ctypes.c_size_t),
            ("peak_nonpaged", ctypes.c_size_t), ("nonpaged", ctypes.c_size_t),
            ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
        ]

    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    counters = Counters(size=ctypes.sizeof(Counters))
    memory = ctypes.windll.psapi.GetProcessMemoryInfo
    memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not memory(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.size):
        raise ctypes.WinError()
    return counters.working / (1024 * 1024)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dir", required=True)
    parser.add_argument("--iterations", type=int, default=20)
    args = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    import numpy as np
    import recorder
    from transcriber import Transcriber

    with tempfile.TemporaryDirectory() as tmp:
        audio, duration = load_audio(synth_wav(str(Path(tmp) / "sample.wav")))
    engine = Transcriber("small.en", args.models_dir, "en", log=lambda _: None,
                         force_device="cpu", accel={"cpu_threads": 4,
                                                     "compute_type": "int8"})
    loads = []
    for _ in range(5):
        started = time.perf_counter()
        engine.load()
        loads.append((time.perf_counter() - started) * 1000)
    reference = engine.transcribe(audio)
    wall, cpu, working = [], [], []
    for _ in range(args.iterations):
        started, cpu_start = time.perf_counter(), time.process_time()
        assert engine.transcribe(audio) == reference
        elapsed = time.perf_counter() - started
        wall.append(elapsed * 1000)
        cpu.append((time.process_time() - cpu_start) / elapsed * 100)
        working.append(working_set_mib())

    capture = recorder.Recorder()
    samples = np.arange(120 * recorder.SAMPLE_RATE, dtype=np.float32)
    capture._chunks = list(np.array_split(samples, 1200))
    preview = []
    for _ in range(500):
        started = time.perf_counter_ns()
        tail = (capture.snapshot_tail() if hasattr(capture, "snapshot_tail")
                else recorder.tail_window(capture.snapshot()))
        preview.append((time.perf_counter_ns() - started) / 1e6)
        assert np.array_equal(tail, samples[-15 * recorder.SAMPLE_RATE:])
    idle = []
    for _ in range(3):
        started, cpu_start = time.perf_counter(), time.process_time()
        time.sleep(1)
        idle.append((time.process_time() - cpu_start) / (time.perf_counter() - started) * 100)

    print(json.dumps({"model": engine.active_model, "compute": engine.compute_type,
                      "cpu_threads": engine.cpu_threads, "clip_seconds": round(duration, 3),
                      "output_sha256": hashlib.sha256(reference.encode()).hexdigest(),
                      "engine_load_ms": summary(loads), "infer_ms": summary(wall),
                      "infer_process_cpu_pct_one_core": summary(cpu),
                      "process_working_set_mib": summary(working),
                      "idle_process_cpu_pct_one_core": summary(idle),
                      "preview_snapshot_ms": summary(preview)}, indent=2))


if __name__ == "__main__":
    main()
