from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent
DOWNLOAD_SCRIPT = SCRIPTS_DIR / "download-with-progress.py"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


download_mod = load_module("download_with_progress_wave4", DOWNLOAD_SCRIPT)


def test_download_invalid_url_marks_task_failed_and_cleans_temp(tmp_path: pathlib.Path) -> None:
    destination = tmp_path / "artifact.bin"
    temp_path = pathlib.Path(f"{destination}.part")
    temp_path.write_bytes(b"stale partial data")
    task = download_mod.DownloadTask(1, "broken", "", str(destination))

    with pytest.raises(ValueError):
        download_mod.download_one(task)

    snapshot = task.snapshot()
    assert snapshot["status"] == "failed"
    assert snapshot["error"]
    assert not temp_path.exists()
    assert not destination.exists()


def test_download_destination_setup_failure_marks_task_failed(tmp_path: pathlib.Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"not a directory")
    destination = blocker / "artifact.bin"
    task = download_mod.DownloadTask(1, "blocked", "http://example.invalid/file.bin", str(destination))

    with pytest.raises(OSError):
        download_mod.download_one(task)

    snapshot = task.snapshot()
    assert snapshot["status"] == "failed"
    assert snapshot["error"]
