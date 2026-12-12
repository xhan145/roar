"""faster-whisper wrapper: device autodetect, model management, CPU fallback."""
import importlib.util
from functools import lru_cache
import os
import pathlib
import sys

from faster_whisper import WhisperModel

import paths

GPU_MODEL_EN = "distil-large-v3"     # English-only distillation
GPU_MODEL_MULTI = "large-v3-turbo"   # multilingual, fast
CPU_MODEL_EN = "small.en"
CPU_MODEL_MULTI = "small"


def detect_device() -> str:
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
    except Exception:
        pass
    return "cpu"


def resolve_model(name: str, device: str, language: str = "en",
                  translate: bool = False) -> str:
    if name != "auto":
        return name
    # Translate mode needs a MULTILINGUAL model: the .en distillations cannot
    # run Whisper's translate task, so English-only auto-selection is overruled.
    english = language == "en" and not translate
    if device == "cuda":
        return GPU_MODEL_EN if english else GPU_MODEL_MULTI
    return CPU_MODEL_EN if english else CPU_MODEL_MULTI


def seed_dir(model_name):
    """Bundled offline copy of a model, when the installer shipped one."""
    p = paths.resource_path(os.path.join("models-seed", model_name))
    return p if os.path.isdir(p) else None


@lru_cache(maxsize=1)
def _add_nvidia_dll_dirs():
    """Make pip-installed cuBLAS/cuDNN DLLs (requirements-gpu.txt) loadable.

    ctranslate2 loads these via a plain LoadLibrary, which searches PATH but
    NOT os.add_dll_directory() entries — so prepend to PATH as well.
    """
    bin_dirs = []
    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_nvrtc"):
        try:
            spec = importlib.util.find_spec(pkg)
        except (ImportError, ModuleNotFoundError):
            continue
        if spec and spec.submodule_search_locations:
            bin_dirs.append(pathlib.Path(list(spec.submodule_search_locations)[0]) / "bin")
    if getattr(sys, "frozen", False):
        # PyInstaller onedir: collected nvidia packages live under _internal/
        bundle = pathlib.Path(sys.executable).parent / "_internal" / "nvidia"
        bin_dirs.extend(bundle.glob("*/bin"))
    handles = []
    for bin_dir in dict.fromkeys(bin_dirs):
        if bin_dir.is_dir():
            handles.append(os.add_dll_directory(str(bin_dir)))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
    return handles


class Transcriber:
    def __init__(self, model_name="auto", models_dir="models", language="en",
                 log=print, force_device=None, accel=None, allow_download=True):
        self.requested = model_name
        self.models_dir = models_dir
        self.language = language
        self.log = log
        self.force_device = force_device
        self.allow_download = allow_download
        # the app's config dict (shared by reference) — device/compute/preset
        # are read from it at load() time; None -> Balanced auto defaults.
        self.accel_cfg = accel or {}
        self._model = None
        self.active_model = None
        self.device = None
        self.compute_type = None
        self.backend = "ct2"
        self.cuda_detected = False      # was a CUDA device present at last load?
        self.beam_size = 1              # overwritten from the preset at load()
        self.cpu_threads = 0            # actual CT2 CPU thread count (set at load)
        self.last_infer_ms = 0.0        # real decode time of the last utterance
        self.hotwords = None  # merged vocabulary string; set by the app

    def description(self) -> str:
        if self._model is None:
            return "no model"
        return f"{self.active_model} ({self.device})"

    def load(self, model_name=None):
        """Load the model per the acceleration config, trying the chosen device
        first and ALWAYS keeping a CPU int8 fallback attempt (the safety net)."""
        import hardware_accel
        name = model_name or self.requested
        accel = hardware_accel.detect_acceleration()
        self.cuda_detected = bool(accel.get("cuda"))
        self.beam_size = hardware_accel.beam_size_for(self.accel_cfg)
        self.cpu_threads = hardware_accel.choose_cpu_threads(self.accel_cfg)
        # force_device (smoke test / CUDA self-heal) overrides the config choice
        device = self.force_device or hardware_accel.choose_device(self.accel_cfg, accel)
        gpu_index = int(self.accel_cfg.get("gpu_device_index", 0) or 0)

        translate = bool(self.accel_cfg.get("translate_to_english", False))
        attempts = []
        if device == "cuda":
            attempts.append((resolve_model(name, "cuda", self.language,
                                           translate), "cuda",
                             hardware_accel.choose_compute_type(self.accel_cfg, "cuda", accel),
                             gpu_index))
        # ALWAYS append the CPU fallback (unchanged safety net; never removed)
        attempts.append((resolve_model(name, "cpu", self.language, translate),
                         "cpu",
                         hardware_accel.choose_compute_type(self.accel_cfg, "cpu", accel), 0))

        last_err = None
        for model, dev, compute, dev_index in attempts:
            # source order: local cache -> installer-bundled seed -> download
            sources = [(model, {"download_root": self.models_dir,
                                "local_files_only": True})]
            seed = seed_dir(model)
            if seed:
                sources.append((seed, {}))
            if self.allow_download:
                sources.append((model, {"download_root": self.models_dir}))
            for src, extra in sources:
                try:
                    if dev == "cuda":
                        _add_nvidia_dll_dirs()
                        extra = {**extra, "device_index": dev_index}
                    self.log(f"loading {model} on {dev} ({compute}, {self.cpu_threads} cpu threads)...")
                    self._model = WhisperModel(src, device=dev,
                                               compute_type=compute,
                                               cpu_threads=self.cpu_threads, **extra)
                    self.active_model, self.device, self.compute_type = model, dev, compute
                    self.backend = "ct2"
                    return
                except Exception as e:  # not cached, missing cuDNN, OOM...
                    last_err = e
            self.log(f"load failed for {model} on {dev}: {last_err}")
        raise RuntimeError(f"could not load any model: {last_err}")

    def _run(self, audio) -> str:
        # beam_size from the preset (Fast/Balanced=1, Accurate=5) + no VAD:
        # beam 1 measured 1.66s vs 3.7-4.4s for a ~4s clip on CPU small.en with
        # identical output. The app's RMS gate already rejects silence, which is
        # what vad_filter would protect against. Decoding is lazy in the join
        # below, so the perf_counter spans the real inference work.
        import time
        t0 = time.perf_counter()
        translate = bool(self.accel_cfg.get("translate_to_english", False))
        segments, _info = self._model.transcribe(
            audio,
            task="translate" if translate else "transcribe",
            # translate mode listens to WHATEVER language is spoken, so a
            # pinned source language would only get in the way
            language=(None if (translate or self.language == "auto")
                      else self.language),
            beam_size=self.beam_size, vad_filter=False,
            hotwords=self.hotwords)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        self.last_infer_ms = (time.perf_counter() - t0) * 1000.0
        return text

    def transcribe(self, audio) -> str:
        """audio: float32 mono 16 kHz ndarray, or a path to an audio file."""
        if self._model is None:
            raise RuntimeError("model not loaded")
        try:
            return self._run(audio)
        except Exception as e:
            if self.device == "cuda":
                # CUDA can fail only at inference time (e.g. missing cudnn ops).
                self.log(f"CUDA inference failed ({type(e).__name__}); retrying on CPU")
                self.force_device = "cpu"
                self.allow_download = False
                self._model = None  # release failing GPU model before loading CPU
                self.load()
                return self._run(audio)
            raise


# The shipping backend. CPU int8 is folded in as the always-on fallback attempt
# inside load(), so there is no separate CpuWhisperBackend. See backends/.
FasterWhisperBackend = Transcriber
