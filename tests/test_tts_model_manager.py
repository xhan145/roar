import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

import paths
from tts import model_manager as mm


def make_manifest(files):
    return {
        "engine": "kokoro",
        "model": "Kokoro-82M",
        "model_version": "1.0",
        "package_version": "test",
        "upstream": "hexgrad/Kokoro-82M",
        "revision": "abc",
        "sample_rate": 24000,
        "files": files,
    }


def make_pack(root, entries):
    files = []
    for relative, content in entries.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        files.append({
            "path": relative.replace("\\", "/"),
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "license": "Apache-2.0",
            "origin": "https://huggingface.co/hexgrad/Kokoro-82M",
        })
    manifest = make_manifest(files)
    (root / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    return manifest


def test_verify_and_atomic_install(monkeypatch, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    manifest = make_pack(source, {
        "config.json": b"{}",
        "kokoro-v1_0.pth": b"safe weights",
        "voices/af_heart.pt": b"safe voice",
    })
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    destination = tmp_path / "managed" / "kokoro"
    installed = mm.install_pack(str(source), str(destination))
    assert installed["valid"]
    assert mm.verify_pack(str(destination))["package_version"] == "test"
    assert (destination / "voices" / "af_heart.pt").read_bytes() == b"safe voice"


def test_hash_mismatch_is_a_distinct_failure(monkeypatch, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    manifest = make_pack(source, {"config.json": b"{}"})
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    (source / "config.json").write_bytes(b"tampered")
    with pytest.raises(mm.ModelPackHashMismatch):
        mm.verify_pack(str(source))


def test_manifest_path_traversal_is_rejected(monkeypatch, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    manifest = make_manifest([{
        "path": "../escape.pt",
        "size": 1,
        "sha256": "0" * 64,
        "license": "Apache-2.0",
        "origin": "https://example.invalid",
    }])
    (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    with pytest.raises(mm.ModelPackUnsafe):
        mm.verify_pack(str(source))


def test_remove_refuses_paths_outside_managed_root(monkeypatch, tmp_path):
    managed = tmp_path / "tts"
    managed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(paths, "tts_dir", lambda: str(managed))
    with pytest.raises(mm.ModelPackUnsafe):
        mm.remove_pack(str(outside))


def test_symlink_model_file_is_rejected(monkeypatch, tmp_path):
    source = tmp_path / "source"
    manifest = make_pack(source, {"config.json": b"{}"})
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"{}")
    linked = source / "config.json"
    linked.unlink()
    linked.symlink_to(outside)
    with pytest.raises(mm.ModelPackUnsafe):
        mm.verify_pack(str(source))


def test_nested_depth1_pack_folder_imports(monkeypatch, tmp_path):
    wrapper = tmp_path / "tts"
    inner = wrapper / "kokoro"
    inner.mkdir(parents=True)
    manifest = make_pack(inner, {
        "config.json": b"{}",
        "kokoro-v1_0.pth": b"weights",
        "voices/af_heart.pt": b"voice",
    })
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    destination = tmp_path / "installed"
    installed = mm.import_voice_pack(str(wrapper), str(destination))
    assert installed["valid"]
    assert (destination / "manifest.json").is_file()
    assert (destination / "voices" / "af_heart.pt").read_bytes() == b"voice"


def test_nested_raw_kokoro_folder_imports(monkeypatch, tmp_path):
    payloads = raw_payloads()
    pin_fixture_manifest(monkeypatch, tmp_path, payloads)
    raw = tmp_path / "download" / "Kokoro-82M"
    write_raw_kokoro(raw, payloads)
    destination = tmp_path / "managed" / "kokoro"
    installed = mm.import_voice_pack(str(tmp_path / "download"), str(destination))
    assert installed["valid"]
    assert (destination / "manifest.json").is_file()
    assert (destination / "config.json").read_bytes() == b"{}"


def test_pack_nested_two_levels_down_is_rejected(monkeypatch, tmp_path):
    deep = tmp_path / "a" / "b" / "kokoro"
    deep.mkdir(parents=True)
    manifest = make_pack(deep, {"config.json": b"{}"})
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    with pytest.raises(mm.ModelPackMissing, match="manifest.json"):
        mm.import_voice_pack(str(tmp_path / "a"), str(tmp_path / "installed"))


def test_ambiguous_depth1_packs_are_rejected(monkeypatch, tmp_path):
    wrapper = tmp_path / "downloads"
    first = make_pack(wrapper / "one", {"config.json": b"{}"})
    make_pack(wrapper / "two", {"config.json": b"{}"})
    monkeypatch.setattr(mm, "canonical_manifest", lambda: first)
    with pytest.raises(mm.ModelPackError, match="more than one voice pack"):
        mm.import_voice_pack(str(wrapper), str(tmp_path / "installed"))


def _voice_paths():
    manifest = json.loads(Path(mm.bundled_manifest_path()).read_text(encoding="utf-8"))
    return [entry["path"] for entry in manifest["files"]
            if entry["path"].startswith("voices/") and entry["path"].endswith(".pt")]


def pin_fixture_manifest(monkeypatch, tmp_path, payloads):
    """Point the bundled manifest at fixture hashes for the real pack paths."""
    real = json.loads(Path(mm.bundled_manifest_path()).read_text(encoding="utf-8"))
    files = [entry for entry in real["files"]
             if entry["path"] == "LICENSE-KOKORO-82M.txt"]
    assert files, "bundled manifest must pin the Kokoro license"
    for relative, content in payloads.items():
        files.append({
            "path": relative.replace("\\", "/"),
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "license": "Apache-2.0",
            "origin": "https://huggingface.co/hexgrad/Kokoro-82M",
        })
    manifest = make_manifest(files)
    for key in (
            "engine", "model", "model_version", "package_version", "upstream",
            "revision", "sample_rate"):
        manifest[key] = real[key]
    pinned = tmp_path / "kokoro-model-manifest.json"
    pinned.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(mm, "bundled_manifest_path", lambda: str(pinned))
    return manifest


def write_raw_kokoro(root, payloads):
    for relative, content in payloads.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def raw_payloads():
    voices = _voice_paths()
    assert "voices/af_heart.pt" in voices
    payloads = {
        "config.json": b"{}",
        "kokoro-v1_0.pth": b"weights",
    }
    for relative in voices:
        payloads[relative] = relative.encode("utf-8")
    return payloads


def test_raw_kokoro_folder_matching_bundled_manifest_imports(monkeypatch, tmp_path):
    payloads = raw_payloads()
    pin_fixture_manifest(monkeypatch, tmp_path, payloads)
    raw = tmp_path / "Kokoro-82M"
    write_raw_kokoro(raw, payloads)
    assert not (raw / "manifest.json").exists()
    destination = tmp_path / "managed" / "kokoro"
    installed = mm.import_voice_pack(str(raw), str(destination))
    assert installed["valid"]
    written = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    assert written["model"] == "Kokoro-82M"
    assert written["upstream"] == "hexgrad/Kokoro-82M"
    assert {entry["path"] for entry in written["files"]} >= set(payloads)
    assert (destination / "kokoro-v1_0.pth").read_bytes() == b"weights"
    license_path = destination / "LICENSE-KOKORO-82M.txt"
    bundled_license = Path(paths.resource_path(
        os.path.join("licenses", "Apache-2.0.txt"))).read_bytes()
    assert license_path.read_bytes() == bundled_license


def _license_entry():
    manifest = json.loads(Path(mm.bundled_manifest_path()).read_text(encoding="utf-8"))
    return next(entry for entry in manifest["files"]
                if entry["path"] == "LICENSE-KOKORO-82M.txt")


def _patch_bundled_license(monkeypatch, license_path):
    original = paths.resource_path

    def resource_path(name):
        if str(name).replace("\\", "/") == "licenses/Apache-2.0.txt":
            return str(license_path)
        return original(name)

    monkeypatch.setattr(paths, "resource_path", resource_path)


def test_canonical_license_bytes_accepts_crlf_checkout(monkeypatch, tmp_path):
    entry = _license_entry()
    original = Path(paths.resource_path(
        os.path.join("licenses", "Apache-2.0.txt"))).read_bytes()
    crlf = tmp_path / "Apache-2.0.txt"
    crlf.write_bytes(original.replace(b"\n", b"\r\n"))
    assert len(crlf.read_bytes()) == entry["size"] + original.count(b"\n")
    _patch_bundled_license(monkeypatch, crlf)
    got = mm.canonical_license_bytes()
    assert got == original
    assert len(got) == entry["size"]
    assert hashlib.sha256(got).hexdigest() == entry["sha256"]


def test_canonical_license_bytes_rejects_edited_license(monkeypatch, tmp_path):
    original = Path(paths.resource_path(
        os.path.join("licenses", "Apache-2.0.txt"))).read_bytes()
    edited = tmp_path / "Apache-2.0.txt"
    edited.write_bytes(original.replace(b"Apache", b"Apach3", 1))
    _patch_bundled_license(monkeypatch, edited)
    with pytest.raises(mm.ModelPackHashMismatch, match="LICENSE-KOKORO-82M.txt"):
        mm.canonical_license_bytes()


def test_symlinked_bundled_license_is_rejected(monkeypatch, tmp_path):
    original = Path(paths.resource_path(
        os.path.join("licenses", "Apache-2.0.txt"))).read_bytes()
    target = tmp_path / "Apache-2.0-real.txt"
    target.write_bytes(original)
    link = tmp_path / "Apache-2.0.txt"
    link.symlink_to(target)
    _patch_bundled_license(monkeypatch, link)
    with pytest.raises(mm.ModelPackUnsafe, match="link"):
        mm.canonical_license_bytes()


def test_crlf_license_in_raw_folder_installs_pinned_lf(monkeypatch, tmp_path):
    payloads = raw_payloads()
    pin_fixture_manifest(monkeypatch, tmp_path, payloads)
    raw = tmp_path / "Kokoro-82M"
    write_raw_kokoro(raw, payloads)
    original = Path(paths.resource_path(
        os.path.join("licenses", "Apache-2.0.txt"))).read_bytes()
    (raw / "LICENSE-KOKORO-82M.txt").write_bytes(original.replace(b"\n", b"\r\n"))
    destination = tmp_path / "managed" / "kokoro"
    installed = mm.import_voice_pack(str(raw), str(destination))
    assert installed["valid"]
    assert (destination / "LICENSE-KOKORO-82M.txt").read_bytes() == original


def test_model_and_config_newlines_are_not_normalized(monkeypatch, tmp_path):
    payloads = raw_payloads()
    pin_fixture_manifest(monkeypatch, tmp_path, payloads)
    raw = tmp_path / "Kokoro-82M"
    write_raw_kokoro(raw, payloads)
    (raw / "config.json").write_bytes(payloads["config.json"] + b"\r\n")
    destination = tmp_path / "managed" / "kokoro"
    with pytest.raises(mm.ModelPackHashMismatch, match="config.json"):
        mm.import_voice_pack(str(raw), str(destination))
    assert not (destination / "manifest.json").exists()


def test_raw_kokoro_folder_with_bad_hash_is_rejected(monkeypatch, tmp_path):
    payloads = raw_payloads()
    pin_fixture_manifest(monkeypatch, tmp_path, payloads)
    raw = tmp_path / "Kokoro-82M"
    write_raw_kokoro(raw, payloads)
    # Same size, different bytes: a size-only check must not accept this.
    (raw / "kokoro-v1_0.pth").write_bytes(b"weighTS")
    destination = tmp_path / "managed" / "kokoro"
    with pytest.raises(mm.ModelPackHashMismatch, match="kokoro-v1_0.pth"):
        mm.import_voice_pack(str(raw), str(destination))
    assert not (destination / "manifest.json").exists()


def _zip_tree(source, archive, root=None):
    root = source if root is None else root
    with zipfile.ZipFile(archive, "w") as handle:
        for path in source.rglob("*"):
            if path.is_file():
                handle.write(path, path.relative_to(root).as_posix())


def test_zip_voice_pack_imports(monkeypatch, tmp_path):
    source = tmp_path / "pack"
    manifest = make_pack(source, {
        "config.json": b"{}",
        "kokoro-v1_0.pth": b"weights",
        "voices/af_heart.pt": b"voice",
    })
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    archive = tmp_path / "roar-kokoro-voice-pack.zip"
    _zip_tree(source, archive)
    destination = tmp_path / "installed"
    installed = mm.import_voice_pack(str(archive), str(destination))
    assert installed["valid"]
    assert (destination / "manifest.json").is_file()
    assert (destination / "voices" / "af_heart.pt").read_bytes() == b"voice"


def test_nested_zip_voice_pack_imports(monkeypatch, tmp_path):
    inner = tmp_path / "wrapped" / "kokoro"
    inner.mkdir(parents=True)
    manifest = make_pack(inner, {
        "config.json": b"{}",
        "kokoro-v1_0.pth": b"weights",
        "voices/af_heart.pt": b"voice",
    })
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    archive = tmp_path / "nested.zip"
    _zip_tree(inner, archive, root=tmp_path / "wrapped")
    destination = tmp_path / "installed"
    assert mm.import_voice_pack(str(archive), str(destination))["valid"]


def test_zip_slip_is_rejected(tmp_path):
    archive = tmp_path / "slip.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("../escape.pt", b"pwned")
    destination = tmp_path / "installed"
    with pytest.raises(mm.ModelPackUnsafe):
        mm.import_voice_pack(str(archive), str(destination))
    assert list(tmp_path.rglob("escape.pt")) == []
    assert not destination.exists()


def test_zip_reparse_point_is_rejected(tmp_path):
    archive = tmp_path / "reparse.zip"
    payload = b"{}"
    with zipfile.ZipFile(archive, "w") as handle:
        info = zipfile.ZipInfo("config.json")
        info.external_attr = 0x400
        handle.writestr(info, payload)
    with pytest.raises(mm.ModelPackUnsafe, match="reparse"):
        mm.import_voice_pack(str(archive), str(tmp_path / "installed"))


def test_zip_bad_hash_is_rejected(monkeypatch, tmp_path):
    source = tmp_path / "pack"
    manifest = make_pack(source, {
        "config.json": b"{}",
        "kokoro-v1_0.pth": b"weights",
        "voices/af_heart.pt": b"voice",
    })
    monkeypatch.setattr(mm, "canonical_manifest", lambda: manifest)
    (source / "kokoro-v1_0.pth").write_bytes(b"weighTS")
    archive = tmp_path / "bad.zip"
    _zip_tree(source, archive)
    destination = tmp_path / "installed"
    with pytest.raises(mm.ModelPackHashMismatch):
        mm.import_voice_pack(str(archive), str(destination))
    assert not (destination / "manifest.json").exists()
