"""Private Windows smoke subprocess, isolated from the user's running ROAR."""
import os
from pathlib import Path
import sys
import uuid


def command(tmp_path, *flags):
    if sys.platform != "win32":
        return [sys.executable, "app.py", *flags, "--smoke"]
    return [sys.executable, "-m", "tests.smoke_process", str(tmp_path), *flags, "--smoke"]


def main():
    root = Path(sys.argv.pop(1))
    os.environ["APPDATA"] = os.environ["LOCALAPPDATA"] = str(root)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import autostart
    import paths
    import single_instance

    # Keep the production resources/model seed, with writable paths in pytest's temp dir.
    paths._data_dir = lambda: str(root)
    paths.config_path = lambda: str(root / "config.json")
    paths.legacy_grant_path = lambda: str(root / "legacy_grant.json")
    paths.license_path = lambda: str(root / "license.json")
    paths.trial_state_path = lambda: str(root / "trial.json")
    autostart.get = lambda _: None
    name = r"Local\ROARSourceSmoke-" + uuid.uuid4().hex
    single_instance.acquire = lambda: single_instance._acquire_windows(name)
    if "--settings" in sys.argv:
        import settings_ui
        settings_ui.SETTINGS_MUTEX = name
    import app
    app.main()


if __name__ == "__main__":
    main()
