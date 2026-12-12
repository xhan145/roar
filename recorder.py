"""Microphone capture (16 kHz mono float32), RMS energy gate, feedback tones."""
import threading
import time

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
MAX_RECORD_SECONDS = 300
RECORD_LIMIT_MESSAGE = "Recording reached the five-minute limit."


def rms(audio: np.ndarray) -> float:
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


def normalize_level(rms_val: float) -> float:
    """Map block RMS to a 0..1 display level for the overlay bars."""
    return min(1.0, rms_val / 0.08)


def tail_window(audio, seconds=15.0):
    """Last N seconds of a buffer (whole buffer when shorter)."""
    n = int(seconds * SAMPLE_RATE)
    return audio if audio.size <= n else audio[-n:]


def passes_gate(audio: np.ndarray, threshold: float, min_duration_s: float) -> bool:
    """True when the clip is long enough and loud enough to be worth transcribing."""
    if audio.size < int(max(0.0, min_duration_s) * SAMPLE_RATE):
        return False
    return rms(audio) >= threshold


def make_tone(freq_hz: float, ms: int, amplitude: float = 0.1) -> np.ndarray:
    n = int(SAMPLE_RATE * ms / 1000)
    t = np.linspace(0, ms / 1000, n, endpoint=False)
    tone = (amplitude * np.sin(2 * np.pi * freq_hz * t)).astype(np.float32)
    fade = max(1, int(SAMPLE_RATE * 0.005))  # 5 ms fade to avoid clicks
    env = np.ones(n, dtype=np.float32)
    env[:fade] = np.linspace(0.0, 1.0, fade)
    env[-fade:] = np.linspace(1.0, 0.0, fade)
    return tone * env


def make_chime(freqs, note_ms=110, overlap_ms=40, amplitude=0.07):
    """Soft overlapping notes with exponential decay — no assets needed."""
    notes = []
    for f in freqs:
        n = int(SAMPLE_RATE * note_ms / 1000)
        t = np.linspace(0, note_ms / 1000, n, endpoint=False)
        env = np.exp(-t * 22.0).astype(np.float32)
        notes.append((amplitude * np.sin(2 * np.pi * f * t)).astype(np.float32) * env)
    step = max(1, int(SAMPLE_RATE * (note_ms - overlap_ms) / 1000))
    total = step * (len(freqs) - 1) + len(notes[0])
    out = np.zeros(total, dtype=np.float32)
    for i, note in enumerate(notes):
        out[i * step:i * step + len(note)] += note
    return np.clip(out, -1.0, 1.0)


TONES = {
    "start": make_chime([523.25, 659.25]),   # C5 -> E5, gentle rise
    "stop": make_chime([659.25, 523.25]),    # mirror fall
    "error": make_chime([165.0, 165.0], note_ms=90, overlap_ms=0),
}


def play_tone(kind: str, enabled: bool = True):
    if not enabled:
        return
    try:
        sd.play(TONES[kind], SAMPLE_RATE)  # non-blocking, default output device
    except Exception:
        pass  # audio feedback is never worth crashing over


class Recorder:
    """Buffers microphone audio between start() and stop()."""

    def __init__(self, device=None, on_level=None):
        self.device = device  # None = system default input
        self.on_level = on_level  # optional callback(0..1) per audio block
        self._stream = None
        self._chunks = []
        self._lock = threading.Lock()
        self._rate = SAMPLE_RATE
        self._count = 0
        self._last_block = 0.0
        self._invalid = False

    def start(self):
        if self._stream is not None:
            return
        info = sd.query_devices(self.device, "input")
        native = int(info["default_samplerate"])
        last_error = None
        for rate in dict.fromkeys((SAMPLE_RATE, native)):
            if not 8000 <= rate <= 192000:
                continue
            with self._lock:
                self._rate = rate
                self._count = 0
                self._last_block = time.monotonic()
                self._invalid = False
                self._chunks = []
            stream = None
            try:
                stream = sd.InputStream(
                    samplerate=rate, channels=1, dtype="float32",
                    device=self.device, callback=self._callback)
                stream.start()
                self._stream = stream
                return
            except (sd.PortAudioError, ValueError, OSError) as exc:
                last_error = exc
                if stream is not None:
                    stream.close()
        with self._lock:
            self._chunks = []
        raise RuntimeError("microphone could not start") from last_error

    def _callback(self, indata, frames, time_info, status):
        mono = indata[:, 0]
        with self._lock:
            self._last_block = time.monotonic()
            if not np.isfinite(mono).all():
                self._invalid = True
                return
            room = MAX_RECORD_SECONDS * self._rate - self._count
            if room > 0 and frames:
                block = mono[:room].copy()
                self._chunks.append(block)
                self._count += block.size
        if self.on_level is not None:
            try:
                self.on_level(normalize_level(rms(mono)))
            except Exception:
                pass  # level feed is cosmetic

    def snapshot(self):
        """Copy of everything recorded so far, without stopping the stream."""
        return self._snapshot()

    def snapshot_tail(self, seconds=15):
        """Materialize only the tail that preview inference can consume."""
        return self._snapshot(seconds)

    def _snapshot(self, seconds=None):
        with self._lock:
            rate = self._rate
            if seconds is None:
                chunks = self._chunks[:]
            else:
                remaining = int(seconds * rate)
                chunks = []
                for block in reversed(self._chunks):
                    if remaining <= 0:
                        break
                    chunks.append(block[-remaining:])
                    remaining -= block.size
                chunks.reverse()
        return self._flatten(chunks, rate)

    @staticmethod
    def _flatten(chunks, rate):
        if not chunks:
            return np.empty(0, dtype=np.float32)
        audio = np.concatenate(chunks)
        if rate == SAMPLE_RATE:
            return audio
        import av
        frame = av.AudioFrame.from_ndarray(audio[None, :], format="flt", layout="mono")
        frame.sample_rate = rate
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        output = resampler.resample(frame) + resampler.resample(None)
        return np.concatenate([part.to_ndarray().ravel() for part in output]) if output else (
            np.empty(0, dtype=np.float32))

    def health(self):
        with self._lock:
            invalid = self._invalid
            limit = self._count >= MAX_RECORD_SECONDS * self._rate
            stale = time.monotonic() - self._last_block > 2.0
        if invalid:
            return "Microphone sent invalid audio. Reconnect it and try again."
        if limit:
            return RECORD_LIMIT_MESSAGE
        stream = self._stream
        if stream is not None:
            try:
                if stale or not stream.active:
                    return "Microphone stopped responding. Reconnect it and try again."
            except (sd.PortAudioError, OSError):
                return "Microphone stopped responding. Reconnect it and try again."
        return None

    def stop(self, *, discard=False) -> np.ndarray:
        stream, self._stream = self._stream, None
        try:
            if stream is not None:
                try:
                    stream.abort() if discard else stream.stop()
                finally:
                    stream.close()
        finally:
            with self._lock:
                chunks, self._chunks = self._chunks, []
                rate = self._rate
                invalid = self._invalid
                self._count = 0
        if invalid and not discard:
            raise ValueError("invalid microphone audio")
        return self._flatten([] if discard else chunks, rate)


def list_input_devices():
    """[(index, name)] for input-capable devices on the default host API,
    prefixed with (None, 'System default')."""
    devices = [(None, "System default")]
    try:
        hostapi_index = sd.default.hostapi
        if hostapi_index < 0:
            hostapi_index = 0
        hostapi = sd.query_hostapis(hostapi_index)
        for idx in hostapi["devices"]:
            info = sd.query_devices(idx)
            if info["max_input_channels"] > 0:
                devices.append((idx, info["name"]))
    except Exception:
        pass
    return devices
