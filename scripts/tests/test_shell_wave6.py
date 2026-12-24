from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
from typing import Dict, List

import pytest


SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent

COMMON_SCRIPT = SCRIPTS_DIR / "android-build-common.sh"
PUBLISH_SCRIPT = SCRIPTS_DIR / "publish-sillydroid-site-release-state.sh"
APK_SCRIPT = SCRIPTS_DIR / "build-tavern-android-apk.sh"
RESOLVE_SCRIPT = SCRIPTS_DIR / "resolve-tavern-build-plan.sh"
READ_CONFIG_SCRIPT = SCRIPTS_DIR / "read-sillydroid-build-config.py"


def find_bash() -> str:
    bash = shutil.which("bash")
    if bash:
        return bash
    for candidate in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if pathlib.Path(candidate).is_file():
            return candidate
    raise RuntimeError("bash is required to run shell script tests")


def offline_env(tmp_path: pathlib.Path) -> Dict[str, str]:
    env = os.environ.copy()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[key] = "http://127.0.0.1:1"
    for key in ("NO_PROXY", "no_proxy"):
        env[key] = ""
    return env


def isolated_tmp_env(tmp_path: pathlib.Path) -> Dict[str, str]:
    env = offline_env(tmp_path)
    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir(exist_ok=True)
    for key in ("TMPDIR", "TMP", "TEMP"):
        env[key] = str(tmp_dir)
    return env


def make_script_workspace(tmp_path: pathlib.Path, *script_names: str) -> pathlib.Path:
    workspace = tmp_path / "workspace"
    scripts = workspace / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in script_names:
        shutil.copy2(SCRIPTS_DIR / name, scripts / name)
    return workspace


def test_download_queue_cleans_manifest_on_failure(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(tmp_path, "android-build-common.sh")
    progress_script = workspace / "scripts" / "download-with-progress.py"
    progress_script.write_text("import sys\nsys.exit(7)\n", encoding="utf-8")

    destination = workspace / "out" / "artifact.zip"
    completed = subprocess.run(
        [
            find_bash(),
            "-c",
            'set -euo pipefail; source "$1"; sillydroid_download_file_if_missing "https://example.invalid/artifact.zip" "$2"',
            "bash",
            (workspace / "scripts" / "android-build-common.sh").as_posix(),
            destination.as_posix(),
        ],
        check=False,
        capture_output=True,
        text=True,
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 7, completed.stderr
    assert not destination.exists()
    leaked = list((tmp_path / "tmp").iterdir())
    assert leaked == [], f"temporary download manifest leaked: {leaked}"


@pytest.mark.parametrize("option", ["--repository", "--event-action", "--output"])
def test_publish_script_rejects_missing_option_value(tmp_path: pathlib.Path, option: str) -> None:
    completed = subprocess.run(
        [find_bash(), PUBLISH_SCRIPT.as_posix(), option],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert f"Missing value for {option}" in completed.stderr


def test_publish_script_does_not_swallow_following_option_as_value(tmp_path: pathlib.Path) -> None:
    completed = subprocess.run(
        [find_bash(), PUBLISH_SCRIPT.as_posix(), "--repository", "--event-action", "published"],
        check=False,
        capture_output=True,
        text=True,
        env=offline_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode == 2, completed.stderr
    assert "Missing value for --repository" in completed.stderr


def test_apk_plan_temp_file_cleaned_when_plan_resolution_fails(tmp_path: pathlib.Path) -> None:
    workspace = make_script_workspace(
        tmp_path,
        "build-tavern-android-apk.sh",
        "android-build-common.sh",
        "resolve-tavern-build-plan.sh",
        "read-sillydroid-build-config.py",
    )
    # android-tavern/gradle.properties is intentionally absent so the build plan fails
    # before any network or Android build work is attempted.
    completed = subprocess.run(
        [
            find_bash(),
            (workspace / "scripts" / "build-tavern-android-apk.sh").as_posix(),
            "--tag",
            "1.19.0",
            "--build-type",
            "debug",
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(workspace),
        env=isolated_tmp_env(tmp_path),
        timeout=60,
    )

    assert completed.returncode != 0, completed.stdout
    leaked: List[pathlib.Path] = list((tmp_path / "tmp").iterdir())
    assert leaked == [], f"temporary plan file leaked: {leaked}"
