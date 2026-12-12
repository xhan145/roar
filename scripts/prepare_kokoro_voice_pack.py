"""Explicitly download and install ROAR's pinned offline Kokoro voice pack.

No application code calls this script. Network activity occurs only with the
explicit --download flag.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import paths
from tts import model_manager


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true",
                        help="explicitly fetch pinned files from Hugging Face")
    parser.add_argument("--source",
                        help="existing offline directory containing pinned files")
    parser.add_argument("--destination", default=paths.tts_model_dir())
    parser.add_argument(
        "--zip",
        action="store_true",
        help=("write roar-kokoro-voice-pack.zip and "
              "roar-kokoro-voice-pack.zip.sha256 next to --destination"),
    )
    args = parser.parse_args()
    if bool(args.download) == bool(args.source):
        parser.error("choose exactly one of --download or --source")

    source = os.path.abspath(args.source) if args.source else None
    if args.download:
        from huggingface_hub import hf_hub_download
    manifest = model_manager.canonical_manifest()
    parent = os.path.dirname(os.path.abspath(args.destination))
    os.makedirs(parent, exist_ok=True)
    stage = tempfile.mkdtemp(prefix=".kokoro-prepare-", dir=parent)
    try:
        for index, entry in enumerate(manifest["files"], 1):
            relative = entry["path"]
            print(f"[{index}/{len(manifest['files'])}] {relative}")
            target = os.path.join(stage, *relative.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if relative == "LICENSE-KOKORO-82M.txt":
                # Copy the pinned LF bytes. A Windows checkout of
                # licenses/Apache-2.0.txt is often CRLF, which fails the
                # manifest size check before any model file is hashed.
                payload = model_manager.canonical_license_bytes(manifest)
                with open(target, "wb") as handle:
                    handle.write(payload)
                continue
            elif args.download:
                cached = hf_hub_download(
                    repo_id=manifest["upstream"],
                    filename=relative,
                    revision=manifest["revision"],
                )
                source_file = cached
            else:
                source_file = os.path.join(source, *relative.split("/"))
            shutil.copyfile(source_file, target)
        with open(os.path.join(stage, "manifest.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)
        model_manager.verify_pack(stage, verify_hashes=True)
        result = model_manager.install_pack(stage, args.destination)
    finally:
        if os.path.isdir(stage):
            shutil.rmtree(stage)
    result.pop("path", None)
    print(json.dumps(result, indent=2))
    if args.zip:
        destination = os.path.abspath(args.destination)
        zip_path = os.path.join(
            os.path.dirname(destination), "roar-kokoro-voice-pack.zip")
        archive, sidecar = write_release_zip(destination, zip_path)
        print(f"wrote {archive}")
        print(f"wrote {sidecar}")


def write_release_zip(pack_dir, zip_path):
    """Zip a verified pack and write a SHA-256 sidecar. No network access."""
    pack_dir = os.path.abspath(pack_dir)
    manifest = model_manager.verify_pack(pack_dir, verify_hashes=True)
    zip_path = os.path.abspath(zip_path)
    parent = os.path.dirname(zip_path)
    os.makedirs(parent, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for entry in manifest["files"]:
            relative = entry["path"]
            full = os.path.join(pack_dir, *relative.split("/"))
            archive.write(full, relative.replace("\\", "/"))
        archive.write(os.path.join(pack_dir, "manifest.json"), "manifest.json")
    digest = hashlib.sha256()
    with open(zip_path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    sidecar = zip_path + ".sha256"
    with open(sidecar, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{digest.hexdigest()}  {os.path.basename(zip_path)}\n")
    return zip_path, sidecar


if __name__ == "__main__":
    main()
