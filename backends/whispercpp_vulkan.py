"""whisper.cpp Vulkan GPU backend (AMD / Intel / NVIDIA).

Runs Whisper on any Vulkan-1.3 GPU via a warm local `whisper-server` subprocess
bound to loopback only — the model loads onto the GPU once and stays resident,
each dictation POSTs a 16 kHz WAV to `/inference` and gets text back. 100%
offline (no network in the transcription path; the one-time binary/model fetch
is handled by `whispercpp_assets`). Satisfies `backends.TranscriberBackend`.

If the server can't start (no Vulkan GPU, download failed, port issues), `load()`
raises and the caller falls back to the CTranslate2 CPU path.
"""
import json
import http.client
from io import BytesIO
import os
import socket
import subprocess
import time
import wave

import numpy as np

import paths
import whispercpp_assets as assets

_CREATE_NO_WINDOW = 0x08000000  # Windows: no console window for the subprocess


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_wav_16k(audio, path) -> None:
    """Write mono 16 kHz 16-bit PCM WAV. `audio` is a float32 ndarray in
    [-1, 1] (or already int16)."""
    a = np.asarray(audio)
    if a.dtype != np.int16:
        a = np.clip(a, -1.0, 1.0)
        a = (a * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(a.tobytes())


def parse_response(data: dict) -> str:
    """Pull the transcript out of a whisper-server /inference JSON reply."""
    return (data.get("text") or "").strip()


def _lang_flag(model_name: str, language: str) -> str:
    if model_name.endswith(".en"):
        return "en"
    return "auto" if (language or "en") in ("auto", "") else language


class WhisperCppVulkanBackend:
    backend = "whispercpp_vulkan"

    def __init__(self, model_name="auto", models_dir="models", language="en",
                 log=print, accel=None, progress=None):
        self.requested = model_name
        self.models_dir = models_dir
        self.language = language
        self.log = log
        self.progress = progress
        self.accel_cfg = accel or {}
        self.allow_download = True
        self.device = None
        self.active_model = None
        self.compute_type = "ggml"
        self.beam_size = 1
        self.cpu_threads = 0
        self.cuda_detected = False
        self.last_infer_ms = 0.0
        self.hotwords = None  # whisper-server has no hotword arg; accepted, unused
        self._proc = None
        self._port = None

    def _model_name(self) -> str:
        req = self.requested
        if req and req != "auto" and req in assets.MODELS:
            return req
        return assets.model_for(self.language)

    def load(self, model_name=None) -> None:
        bin_dir = paths.vulkan_dir()
        name = self._model_name()
        if self.allow_download:
            server = assets.ensure_binary(bin_dir, self.log, self.progress)
            model = assets.ensure_model(self.models_dir, name, self.log, self.progress)
        else:
            server = assets.server_path(bin_dir)
            model = assets.model_path(self.models_dir, name)
            if not assets.bin_present(bin_dir) or not assets.model_present(self.models_dir, name):
                raise RuntimeError("Vulkan assets are not installed")
        port = _free_port()
        flags = _CREATE_NO_WINDOW if os.name == "nt" else 0
        self.log(f"starting Vulkan whisper-server ({name}) on 127.0.0.1:{port}...")
        # Discard the server's stdout/stderr: reading a pipe risks a
        # buffering deadlock, and an UNdrained pipe can block the server once its
        # buffer fills. Readiness is detected by the port accepting connections
        # (whisper-server listens only after the model is fully loaded).
        self._proc = subprocess.Popen(
            [server, "-m", model, "--host", "127.0.0.1", "--port", str(port),
             "-l", _lang_flag(name, self.language)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags, cwd=bin_dir)
        self._port = port
        if not self._wait_ready(timeout=90):
            self.close()
            raise RuntimeError("Vulkan whisper-server did not become ready")
        self.device = "Vulkan (GPU)"
        self.active_model = name

    def _wait_ready(self, timeout=90) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self._proc.poll() is not None:
                return False  # process died during load
            try:
                with socket.create_connection(("127.0.0.1", self._port), 0.5):
                    return True  # listening -> model loaded and serving
            except OSError:
                time.sleep(0.15)
        return False

    def transcribe(self, audio) -> str:
        if isinstance(audio, (str, os.PathLike)):
            with open(audio, "rb") as fh:
                wav = fh.read(16_000_001)
        else:
            with BytesIO() as buffer:
                write_wav_16k(audio, buffer)
                wav = buffer.getvalue()
        if len(wav) > 16_000_000:
            raise ValueError("audio exceeds the Vulkan input limit")
        t0 = time.perf_counter()
        text = self._post(wav)
        self.last_infer_ms = (time.perf_counter() - t0) * 1000.0
        return text

    def _post(self, wav) -> str:
        if self._proc is None or self._proc.poll() is not None:
            raise RuntimeError("local Vulkan process exited")
        boundary = "----roar" + str(int(time.perf_counter() * 1e6))
        pre = []
        for name, value in (("temperature", "0"), ("response_format", "json")):
            pre.append(
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f'name="{name}"\r\n\r\n{value}\r\n'.encode())
        pre.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="file"; filename="a.wav"\r\n'
            f"Content-Type: audio/wav\r\n\r\n".encode())
        body = b"".join(pre) + wav + f"\r\n--{boundary}--\r\n".encode()
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=120)
        try:
            conn.request("POST", "/inference", body=body, headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError("local Vulkan inference failed")
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError("Vulkan response exceeds the size limit")
            data = json.loads(raw)
        finally:
            conn.close()
        return parse_response(data)

    def description(self) -> str:
        if self.active_model is None:
            return "no model"
        return f"{self.active_model} (Vulkan GPU)"

    def close(self) -> None:
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
