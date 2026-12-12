"""Trusted local Kokoro voice-pack verification and atomic installation."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from typing import Callable

import paths

MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 64 * 1024
MAX_PACK_FILES = 32
_REPARSE_POINT = 0x400
_MAX_ZIP_ENTRIES = 64
_MAX_ZIP_UNCOMPRESSED = 1024 * 1024 * 1024
_LICENSE_FILE = "LICENSE-KOKORO-82M.txt"
MISSING_PACK_MESSAGE = (
    "Expected a ROAR Kokoro voice-pack .zip or folder containing manifest.json, "
    "or a verified Kokoro-82M folder with config.json, kokoro-v1_0.pth, and "
    "voice files. See docs/TTS_TROUBLESHOOTING.md."
)
AMBIGUOUS_PACK_MESSAGE = (
    "That folder contains more than one voice pack. Select a single ROAR "
    "Kokoro voice-pack .zip or folder containing manifest.json, or one "
    "verified Kokoro-82M folder with config.json, kokoro-v1_0.pth, and voice "
    "files. See docs/TTS_TROUBLESHOOTING.md."
)
RUNTIME_EXPECTED = (
    r"%LOCALAPPDATA%\ROAR\tts\runtime\Scripts\python.exe or py -3.12"
)
_py312_probe = None


class ModelPackError(RuntimeError):
    category = "invalid_pack"


class ModelPackMissing(ModelPackError):
    category = "missing_pack"


class ModelPackHashMismatch(ModelPackError):
    category = "hash_mismatch"


class ModelPackUnsafe(ModelPackError):
    category = "unsafe_path"


def bundled_manifest_path() -> str:
    return paths.resource_path(os.path.join(
        "tts", "assets", "kokoro-model-manifest.json"))


def canonical_manifest() -> dict:
    return _read_json(bundled_manifest_path())


def default_pack_dir() -> str:
    return paths.tts_model_dir()


def configured_pack_dir(config: dict | None = None) -> str:
    value = (config or {}).get("tts_model_path")
    if isinstance(value, str) and value.strip():
        return os.path.abspath(value)
    return default_pack_dir()


def kokoro_runtime_status() -> dict:
    """Python 3.12 runtime readiness, independent of the voice pack.

    Checks the isolated runtime interpreter and, on Windows, ``py -3.12``.
    Does not import Kokoro or contact the network.
    """
    isolated = paths.tts_runtime_python()
    if _is_regular_file(isolated):
        return {"ready": True, "source": "isolated", "expected": RUNTIME_EXPECTED}
    if _py312_launcher_ready():
        return {"ready": True, "source": "py-3.12", "expected": RUNTIME_EXPECTED}
    return {"ready": False, "source": "", "expected": RUNTIME_EXPECTED}


def inspect_pack(pack_dir: str | None = None, *, verify_hashes=True) -> dict:
    pack_dir = os.path.abspath(pack_dir or default_pack_dir())
    result = {
        "installed": False,
        "valid": False,
        "status": "not_installed",
        "error_category": "",
        "model": "Kokoro-82M",
        "model_version": "1.0",
        "package_version": "1.0-roar.1",
        "sample_rate": 24_000,
        "disk_bytes": 0,
        "path": pack_dir,
    }
    try:
        manifest = verify_pack(pack_dir, verify_hashes=verify_hashes)
        result.update(
            installed=True,
            valid=True,
            status="ready",
            model=manifest["model"],
            model_version=manifest["model_version"],
            package_version=manifest["package_version"],
            sample_rate=manifest["sample_rate"],
            disk_bytes=sum(int(f["size"]) for f in manifest["files"]),
        )
    except ModelPackMissing as exc:
        result.update(status="not_installed", error_category=exc.category)
    except ModelPackError as exc:
        result.update(installed=os.path.isdir(pack_dir), status="invalid",
                      error_category=exc.category)
    return result


def verify_pack(pack_dir: str, *, verify_hashes=True) -> dict:
    root = os.path.abspath(pack_dir)
    if not os.path.isdir(root):
        raise ModelPackMissing("local voice pack is not installed")
    if _is_reparse(root):
        raise ModelPackUnsafe("voice-pack root cannot be a reparse point")
    manifest_path = os.path.join(root, MANIFEST_NAME)
    if not os.path.isfile(manifest_path):
        raise ModelPackMissing("manifest.json is missing")
    if _is_reparse(manifest_path):
        raise ModelPackUnsafe("manifest cannot be a link")
    actual = _read_json(manifest_path)
    expected = canonical_manifest()
    _validate_manifest_shape(actual)
    if _manifest_identity(actual) != _manifest_identity(expected):
        raise ModelPackError("manifest provenance is not supported")

    expected_files = {entry["path"]: entry for entry in expected["files"]}
    actual_files = {entry["path"]: entry for entry in actual["files"]}
    if actual_files != expected_files:
        raise ModelPackError("manifest file inventory does not match ROAR's pin")

    for relative, entry in expected_files.items():
        full = _safe_child(root, relative)
        if not os.path.isfile(full):
            raise ModelPackMissing(f"required file is missing: {relative}")
        if _is_reparse(full):
            raise ModelPackUnsafe(f"linked model file rejected: {relative}")
        if os.path.getsize(full) != int(entry["size"]):
            raise ModelPackHashMismatch(f"size mismatch: {relative}")
        if verify_hashes and _sha256(full) != entry["sha256"]:
            raise ModelPackHashMismatch(f"hash mismatch: {relative}")
    return actual


def install_pack(
    source_dir: str,
    destination: str | None = None,
    *,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict:
    """Verify, copy only pinned files, verify again, then atomically activate."""
    source = os.path.abspath(source_dir)
    destination = os.path.abspath(destination or default_pack_dir())
    manifest = verify_pack(source, verify_hashes=True)
    parent = os.path.dirname(destination)
    os.makedirs(parent, exist_ok=True)
    if _is_reparse(parent):
        raise ModelPackUnsafe("destination parent cannot be a reparse point")
    stage = tempfile.mkdtemp(prefix=".kokoro-stage-", dir=parent)
    backup = destination + ".previous"
    activated = False
    try:
        files = manifest["files"]
        for index, entry in enumerate(files, 1):
            relative = entry["path"]
            src = _safe_child(source, relative)
            dst = _safe_child(stage, relative)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            _copy_regular_file(src, dst)
            if progress:
                progress(relative, index, len(files))
        shutil.copyfile(os.path.join(source, MANIFEST_NAME),
                        os.path.join(stage, MANIFEST_NAME))
        verify_pack(stage, verify_hashes=True)

        if os.path.lexists(backup):
            _safe_remove_tree(backup, parent)
        if os.path.lexists(destination):
            if _is_reparse(destination):
                raise ModelPackUnsafe("installed destination is a reparse point")
            os.replace(destination, backup)
        os.replace(stage, destination)
        activated = True
        if os.path.isdir(backup):
            _safe_remove_tree(backup, parent)
        return inspect_pack(destination, verify_hashes=False)
    except Exception:
        if not activated and os.path.isdir(backup) and not os.path.exists(destination):
            os.replace(backup, destination)
        raise
    finally:
        if os.path.isdir(stage):
            _safe_remove_tree(stage, parent)


def import_voice_pack(
    source: str,
    destination: str | None = None,
    *,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict:
    """Import a folder or .zip voice pack and atomically install it.

    Accepts a ROAR pack with ``manifest.json`` at the selected root or one
    directory level down, or a raw Kokoro-82M folder whose pinned files all
    match ``tts/assets/kokoro-model-manifest.json``. No network access.
    """
    source = os.path.abspath(source)
    if os.path.islink(source) or _is_reparse(source):
        raise ModelPackUnsafe("import source cannot be a link or reparse point")
    temps = []
    try:
        if _is_regular_file(source):
            if not source.lower().endswith(".zip"):
                raise ModelPackMissing(MISSING_PACK_MESSAGE)
            extracted = _extract_zip_archive(source)
            temps.append(extracted)
            search_root = extracted
        elif os.path.isdir(source):
            search_root = source
        else:
            raise ModelPackMissing(MISSING_PACK_MESSAGE)
        pack_dir = locate_import_directory(search_root)
        prepared, owned = _prepare_import_directory(pack_dir)
        temps.extend(owned)
        return install_pack(prepared, destination, progress=progress)
    finally:
        for temp in temps:
            if os.path.isdir(temp):
                shutil.rmtree(temp, ignore_errors=True)


def locate_import_directory(root: str) -> str:
    """Return the one pack directory at ``root`` or one level down."""
    root = os.path.abspath(root)
    if os.path.islink(root) or _is_reparse(root):
        raise ModelPackUnsafe("voice-pack folder cannot be a link or reparse point")
    if not os.path.isdir(root):
        raise ModelPackMissing(MISSING_PACK_MESSAGE)
    manifest = _canonical_or_none()
    if _directory_has_manifest(root) or _has_raw_kokoro_files(root, manifest):
        return root
    matches = []
    try:
        names = sorted(os.listdir(root))
    except OSError as exc:
        raise ModelPackMissing(MISSING_PACK_MESSAGE) from exc
    for name in names:
        child = os.path.join(root, name)
        if os.path.islink(child) or _is_reparse(child):
            continue
        if not os.path.isdir(child):
            continue
        if _directory_has_manifest(child) or _has_raw_kokoro_files(child, manifest):
            matches.append(child)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ModelPackError(AMBIGUOUS_PACK_MESSAGE)
    raise ModelPackMissing(MISSING_PACK_MESSAGE)


def remove_pack(destination: str | None = None) -> bool:
    destination = os.path.abspath(destination or default_pack_dir())
    parent = os.path.abspath(paths.tts_dir())
    if os.path.commonpath([destination, parent]) != parent:
        raise ModelPackUnsafe("only ROAR's managed voice pack can be removed")
    if not os.path.lexists(destination):
        return False
    if _is_reparse(destination):
        raise ModelPackUnsafe("refusing to follow a reparse point")
    _safe_remove_tree(destination, parent)
    return True


def resolve_model_files(pack_dir: str) -> dict:
    verify_pack(pack_dir, verify_hashes=True)
    return {
        "config": _safe_child(pack_dir, "config.json"),
        "model": _safe_child(pack_dir, "kokoro-v1_0.pth"),
        "voices": _safe_child(pack_dir, "voices"),
    }


def _manifest_identity(manifest):
    return tuple(manifest.get(key) for key in (
        "engine", "model", "model_version", "package_version", "upstream",
        "revision", "sample_rate"))


def _validate_manifest_shape(manifest):
    if not isinstance(manifest, dict):
        raise ModelPackError("manifest must be an object")
    files = manifest.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_PACK_FILES:
        raise ModelPackError("manifest file list is invalid")
    seen = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise ModelPackError("manifest file entry is invalid")
        required = ("path", "size", "sha256", "license", "origin")
        if any(key not in entry for key in required):
            raise ModelPackError("manifest file entry is incomplete")
        relative = entry["path"]
        if relative in seen:
            raise ModelPackError("manifest contains duplicate paths")
        seen.add(relative)
        _validate_relative(relative)
        if not isinstance(entry["size"], int) or entry["size"] <= 0:
            raise ModelPackError("manifest size is invalid")
        digest = entry["sha256"]
        if (not isinstance(digest, str) or len(digest) != 64
                or any(ch not in "0123456789abcdef" for ch in digest)):
            raise ModelPackError("manifest hash is invalid")


def _read_json(path):
    try:
        if os.path.getsize(path) > MAX_MANIFEST_BYTES:
            raise ModelPackError("manifest is too large")
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except ModelPackError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelPackError("manifest is unreadable") from exc


def _validate_relative(relative):
    if not isinstance(relative, str) or not relative:
        raise ModelPackUnsafe("empty model path")
    normalized = relative.replace("\\", "/")
    if (normalized.startswith("/") or ":" in normalized
            or any(part in ("", ".", "..") for part in normalized.split("/"))):
        raise ModelPackUnsafe("unsafe model path")
    return normalized


def _safe_child(root, relative):
    normalized = _validate_relative(relative)
    root = os.path.abspath(root)
    full = os.path.abspath(os.path.join(root, *normalized.split("/")))
    if os.path.commonpath([root, full]) != root:
        raise ModelPackUnsafe("model path escapes the pack")
    return full


def _copy_regular_file(source, destination):
    st = os.lstat(source)
    if not stat.S_ISREG(st.st_mode) or _is_reparse(source):
        raise ModelPackUnsafe("only regular model files are accepted")
    with open(source, "rb") as src, open(destination, "xb") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
        return bool(attrs & _REPARSE_POINT)
    except OSError:
        return False


def _is_regular_file(path):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return False
    if bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT):
        return False
    return stat.S_ISREG(st.st_mode)


def _canonical_or_none():
    try:
        return canonical_manifest()
    except ModelPackError:
        return None


def _directory_has_manifest(directory):
    return _is_regular_file(os.path.join(directory, MANIFEST_NAME))


def _required_raw_entries(manifest):
    if not isinstance(manifest, dict):
        return []
    entries = []
    for entry in manifest.get("files") or []:
        if not isinstance(entry, dict):
            return []
        try:
            relative = _validate_relative(entry.get("path"))
        except ModelPackError:
            return []
        if relative == _LICENSE_FILE:
            continue
        entries.append(entry)
    return entries


def _has_raw_kokoro_files(directory, manifest):
    """True when every pinned Kokoro file except the license is a regular file."""
    if not manifest:
        return False
    entries = _required_raw_entries(manifest)
    names = [_validate_relative(entry["path"]) for entry in entries]
    if "config.json" not in names or "kokoro-v1_0.pth" not in names:
        return False
    if not any(name.startswith("voices/") and name.endswith(".pt") for name in names):
        return False
    saw_link = False
    for entry in entries:
        full = _safe_child(directory, entry["path"])
        if os.path.lexists(full) and (os.path.islink(full) or _is_reparse(full)):
            saw_link = True
            continue
        if not _is_regular_file(full):
            return False
    if saw_link:
        raise ModelPackUnsafe("linked model file rejected")
    return True


def _verify_raw_entry(directory, entry):
    relative = entry["path"]
    full = _safe_child(directory, relative)
    if os.path.islink(full) or _is_reparse(full):
        raise ModelPackUnsafe(f"linked model file rejected: {relative}")
    if not _is_regular_file(full):
        raise ModelPackMissing(f"required file is missing: {relative}")
    if os.path.getsize(full) != int(entry["size"]):
        raise ModelPackHashMismatch(f"size mismatch: {relative}")
    if _sha256(full) != entry["sha256"]:
        raise ModelPackHashMismatch(f"hash mismatch: {relative}")
    return full


def canonical_license_bytes(manifest=None) -> bytes:
    """Pinned Apache-2.0 bytes for ``LICENSE-KOKORO-82M.txt``.

    Windows checkouts often rewrite ``licenses/Apache-2.0.txt`` to CRLF.
    Newline normalization applies only to this license text. The returned
    bytes still have to match the pinned size and SHA-256. Model and voice
    files never pass through here.
    """
    manifest = manifest or canonical_manifest()
    entry = _license_entry(manifest)
    bundled = paths.resource_path(os.path.join("licenses", "Apache-2.0.txt"))
    if os.path.islink(bundled) or _is_reparse(bundled):
        raise ModelPackUnsafe("bundled license cannot be a link or reparse point")
    matched = _pinned_license_bytes(_read_regular_bytes(bundled), entry)
    if matched is None:
        raise ModelPackHashMismatch(f"hash mismatch: {_LICENSE_FILE}")
    return matched


def _license_entry(manifest):
    for entry in manifest["files"]:
        if _validate_relative(entry["path"]) == _LICENSE_FILE:
            return entry
    raise ModelPackError("manifest does not pin the Kokoro license")


def _newline_normalized(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _pinned_license_bytes(data, entry):
    """Return the pinned license bytes, or None when ``data`` is not that text."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    data = bytes(data)
    if (len(data) == int(entry["size"])
            and hashlib.sha256(data).hexdigest() == entry["sha256"]):
        return data
    normalized = _newline_normalized(data)
    if normalized == data:
        return None
    if (len(normalized) == int(entry["size"])
            and hashlib.sha256(normalized).hexdigest() == entry["sha256"]):
        return normalized
    return None


def _read_regular_bytes(path):
    if (not path or os.path.islink(path) or _is_reparse(path)
            or not _is_regular_file(path)):
        return None
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _resolve_license_file(directory, entry):
    """Return pinned license bytes from the folder or the bundled copy.

    A CRLF checkout of the same Apache-2.0 text is rewritten to the pinned LF
    bytes. A different file still fails the SHA-256 check. Links are not read.
    """
    local = os.path.join(directory, _LICENSE_FILE)
    bundled = paths.resource_path(os.path.join("licenses", "Apache-2.0.txt"))
    for candidate in (local, bundled):
        matched = _pinned_license_bytes(_read_regular_bytes(candidate), entry)
        if matched is not None:
            return matched
    raise ModelPackHashMismatch(f"hash mismatch: {_LICENSE_FILE}")


def _prepare_import_directory(pack_dir):
    """Return ``(directory, temps)`` where ``directory`` contains manifest.json.

    A raw Kokoro-82M folder is hashed against the bundled manifest first. The
    manifest is written only after every required hash matches.
    """
    pack_dir = os.path.abspath(pack_dir)
    if _directory_has_manifest(pack_dir):
        return pack_dir, []
    expected = canonical_manifest()
    if not _has_raw_kokoro_files(pack_dir, expected):
        raise ModelPackMissing(MISSING_PACK_MESSAGE)
    for entry in _required_raw_entries(expected):
        _verify_raw_entry(pack_dir, entry)
    license_entry = next(
        (entry for entry in expected["files"]
         if _validate_relative(entry["path"]) == _LICENSE_FILE),
        None,
    )
    license_bytes = None
    if license_entry is not None:
        license_bytes = _resolve_license_file(pack_dir, license_entry)
    stage = tempfile.mkdtemp(prefix="roar-kokoro-raw-")
    try:
        for entry in expected["files"]:
            relative = entry["path"]
            destination = _safe_child(stage, relative)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            if _validate_relative(relative) == _LICENSE_FILE:
                with open(destination, "xb") as handle:
                    handle.write(license_bytes)
            else:
                source = _verify_raw_entry(pack_dir, entry)
                _copy_regular_file(source, destination)
        manifest_path = os.path.join(stage, MANIFEST_NAME)
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(expected, handle, indent=2)
            handle.write("\n")
        if _is_reparse(manifest_path):
            raise ModelPackUnsafe("manifest cannot be a link")
        verify_pack(stage, verify_hashes=True)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage, [stage]


def _extract_zip_archive(zip_path):
    stage = tempfile.mkdtemp(prefix="roar-kokoro-zip-")
    try:
        _extract_zip_into(zip_path, stage)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return stage


def _extract_zip_into(zip_path, stage):
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ModelPackError(
            "That file is not a valid voice-pack .zip. " + MISSING_PACK_MESSAGE
        ) from exc
    with archive:
        infos = archive.infolist()
        if not infos:
            raise ModelPackMissing(MISSING_PACK_MESSAGE)
        if len(infos) > _MAX_ZIP_ENTRIES:
            raise ModelPackUnsafe("voice-pack archive has too many entries")
        total = 0
        destinations = set()
        for info in infos:
            _reject_unsafe_zip_entry(info)
            total += max(0, int(info.file_size))
            if total > _MAX_ZIP_UNCOMPRESSED:
                raise ModelPackUnsafe("voice-pack archive is too large")
            target = _zip_destination(stage, info.filename)
            if target in destinations:
                raise ModelPackUnsafe("duplicate archive path")
            destinations.add(target)
        for info in infos:
            target = _zip_destination(stage, info.filename)
            if info.is_dir() or info.filename.endswith("/"):
                os.makedirs(target, exist_ok=True)
                _reject_if_link(target)
                continue
            parent = os.path.dirname(target)
            os.makedirs(parent, exist_ok=True)
            _reject_if_link(parent)
            if os.path.lexists(target):
                raise ModelPackUnsafe("duplicate archive path")
            written = 0
            with archive.open(info, "r") as src, open(target, "xb") as dst:
                while True:
                    block = src.read(1024 * 1024)
                    if not block:
                        break
                    written += len(block)
                    if written > info.file_size or written > _MAX_ZIP_UNCOMPRESSED:
                        raise ModelPackUnsafe("archive entry size does not match")
                    dst.write(block)
            if written != info.file_size:
                raise ModelPackUnsafe("archive entry size does not match")
            _reject_if_link(target)


def _zip_destination(stage, name):
    normalized = name.replace("\\", "/").strip()
    if normalized.endswith("/"):
        normalized = normalized[:-1]
    if not normalized or normalized in (".", ".."):
        raise ModelPackUnsafe("archive path escapes the voice pack")
    try:
        target = _safe_child(stage, normalized)
    except ModelPackUnsafe:
        raise ModelPackUnsafe("archive path escapes the voice pack") from None
    stage_abs = os.path.abspath(stage)
    if os.path.commonpath([stage_abs, os.path.abspath(target)]) != stage_abs:
        raise ModelPackUnsafe("archive path escapes the voice pack")
    current = stage_abs
    relative = os.path.relpath(target, stage_abs)
    parts = [] if relative == "." else relative.split(os.sep)
    for part in parts[:-1]:
        current = os.path.join(current, part)
        if os.path.lexists(current):
            _reject_if_link(current)
    return target


def _reject_unsafe_zip_entry(info):
    name = info.filename
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ModelPackUnsafe("unsafe archive path")
    if info.flag_bits & 0x1:
        raise ModelPackUnsafe("encrypted voice-pack archives are not supported")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or normalized.startswith("//"):
        raise ModelPackUnsafe("archive path escapes the voice pack")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ModelPackUnsafe("archive path escapes the voice pack")
    if ":" in parts[0]:
        raise ModelPackUnsafe("archive path escapes the voice pack")
    unix_mode = (info.external_attr >> 16) & 0xFFFF
    if stat.S_ISLNK(unix_mode):
        raise ModelPackUnsafe("archive entry is a link")
    if info.external_attr & _REPARSE_POINT:
        raise ModelPackUnsafe("archive entry is a reparse point")


def _reject_if_link(path):
    if os.path.islink(path) or _is_reparse(path):
        raise ModelPackUnsafe("voice-pack path cannot be a link or reparse point")


def _py312_launcher_ready():
    """True when Windows ``py -3.12`` runs a local Python 3.12. No network."""
    global _py312_probe
    if os.name != "nt":
        return False
    if _py312_probe is not None:
        return _py312_probe
    if not shutil.which("py"):
        _py312_probe = False
        return False
    try:
        probe = subprocess.run(
            ["py", "-3.12", "-c",
             "import sys; raise SystemExit(0 if sys.version_info[:2]==(3, 12) else 1)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        _py312_probe = False
        return False
    _py312_probe = probe.returncode == 0
    return _py312_probe


def _safe_remove_tree(path, allowed_parent):
    full = os.path.abspath(path)
    parent = os.path.abspath(allowed_parent)
    if os.path.commonpath([full, parent]) != parent or full == parent:
        raise ModelPackUnsafe("unsafe removal target")
    if _is_reparse(full):
        raise ModelPackUnsafe("refusing to remove through a reparse point")
    shutil.rmtree(full)
