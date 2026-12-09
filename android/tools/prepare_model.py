"""Stage the pinned upstream Vosk model for a fully offline APK."""
import argparse
import hashlib
import shutil
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

MODEL = "vosk-model-small-en-us-0.15"
HASH = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
URL = f"https://alphacephei.com/vosk/models/{MODEL}.zip"


def verify(path):
    with path.open("rb") as data:
        actual = hashlib.file_digest(data, "sha256").hexdigest()
    if actual != HASH:
        raise ValueError(f"Unexpected SHA-256 for {path.name}. Expected {HASH}.")


def prepare(archive, output, local_only):
    if not archive.exists():
        if local_only:
            raise FileNotFoundError(archive)
        archive.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
            candidate = Path(temp) / "model.zip"
            with urllib.request.urlopen(URL, timeout=60) as response, candidate.open("wb") as target:
                shutil.copyfileobj(response, target)
            verify(candidate)
            candidate.replace(archive)
    verify(archive)

    model_output = output / "model"
    with ZipFile(archive) as pack:
        for entry in pack.infolist():
            parts = PurePosixPath(entry.filename).parts
            if entry.is_dir() or len(parts) < 2 or parts[0] != MODEL:
                continue
            if ".." in parts or any("\\" in component or ":" in component for component in parts):
                raise ValueError("Unexpected path in the model archive")
            target = model_output.joinpath(*parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with pack.open(entry) as source, target.open("wb") as dest:
                shutil.copyfileobj(source, dest)
    model_output.joinpath("uuid").write_text(HASH + "\n", encoding="ascii")
    shutil.copyfile(Path(__file__).resolve().parents[2] / "licenses/Apache-2.0.txt",
                    output / "ASR-LICENSE.txt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    prepare(args.archive, args.output, args.local_only)
